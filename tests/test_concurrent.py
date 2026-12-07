"""并发正确性测试（N1）：10 线程 × 10 轮（共 100 次尝试）。

验证：
  A) 并发 100 次注册同一用户名，仅 1 次成功，account 表仅 1 行
  B) 并发 100 次发送相同内容，仅 1 次放行（120 秒内限流准确）
结果写入 docs/并发测试结果.txt。
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import auth, realtime, persistent
from app.models import redis_keys as K

TARGET = "并发测试用户"
WORKERS = 10
ROUNDS = 10
PWD_HASH = auth.hash_password("123456")   # 并发时复用同一哈希，避免重复计算


def try_register(_):
    return persistent.create_account(TARGET, PWD_HASH)


def test_username_unique():
    # 清空该用户名后并发注册，唯一索引应只放行 1 次
    realtime.get_client().srem(K.NAMES, TARGET)
    persistent.mysql.execute("DELETE FROM account WHERE nickname=%s", (TARGET,))

    results = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for _ in range(ROUNDS):
            results.extend(ex.map(try_register, range(WORKERS)))
    success = sum(1 for r in results if r)
    rows = persistent.mysql.query(
        "SELECT COUNT(*) AS c FROM account WHERE nickname=%s", (TARGET,))[0]["c"]
    print(f"A) 用户名并发注册：{WORKERS} 线程 × {ROUNDS} 轮，成功 {success} 次，account 行数={rows}")
    assert success == 1, "并发注册用户名不唯一"
    assert rows == 1, "账号表出现重复行"
    return success, rows


def test_spam_limit():
    nick = "刷屏测试用户"
    content = "重复的刷屏内容"
    realtime.get_client().delete(K.spam_key(nick, realtime.content_hash(content)))
    results = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for _ in range(ROUNDS):
            results.extend(ex.map(lambda _: realtime.check_spam(nick, content),
                                  range(WORKERS)))
    passed = sum(1 for r in results if r == 0)
    total = WORKERS * ROUNDS
    print(f"B) 刷屏并发：{WORKERS} 线程 × {ROUNDS} 轮，放行 {passed} 次，拒绝 {total - passed} 次")
    assert passed == 1, "限流不准确"
    return passed


if __name__ == "__main__":
    a = test_username_unique()
    b = test_spam_limit()
    total = WORKERS * ROUNDS
    lines = [
        f"并发测试结果（{WORKERS} 线程 × {ROUNDS} 轮，共 {total} 次尝试）",
        f"A) 用户名并发注册成功 {a[0]} 次，account 行数 {a[1]}（应为 1）",
        f"B) 刷屏并发放行 {b} 次（应为 1），拒绝 {total - b} 次",
        "结论：用户名唯一性与限流在并发下正确。",
    ]
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "docs", "并发测试结果.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("结果已写入", out)
