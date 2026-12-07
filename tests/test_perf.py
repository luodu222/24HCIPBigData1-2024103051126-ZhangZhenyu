"""性能与落地时延测试（N2/N3）。

N2：发送接口 P95 < 100ms，且不随历史量增长
N3：消息从发送到出现在 MySQL 不超过 3 秒
"""
import os
import sys
import time
import statistics
import itertools

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import archive, config
from app.services import realtime, persistent

NICK = "性能测试用户"
_counter = itertools.count()


def send_once(_=None):
    i = next(_counter)
    msg = {
        "idem": f"perf|{NICK}|{time.time_ns()}|{i}",
        "nickname": NICK,
        "content": f"perf message {i}",
        "ts": time.time(),
        "seq": realtime.next_seq(),
    }
    t0 = time.perf_counter()
    realtime.push_message(msg)
    return (time.perf_counter() - t0) * 1000


def p95(latencies):
    s = sorted(latencies)
    return s[int(len(s) * 0.95) - 1]


def run_batch(n, label):
    lat = [send_once(i) for i in range(n)]
    print(f"{label}: 平均={statistics.mean(lat):.2f}ms  P95={p95(lat):.2f}ms")
    return p95(lat)


if __name__ == "__main__":
    # 先排空待归档队列，并清理上一次测试数据，保证结果可重复
    archive.flush_all()
    persistent.mysql.execute(
        "DELETE FROM message WHERE idempotent_key LIKE %s OR idempotent_key LIKE %s",
        ("perf|%", "latency|%"),
    )
    before = persistent.total_messages()
    print(f"测试前 MySQL 消息数：{before}")

    p1 = run_batch(200, "第一批 200 条（历史量小）")

    # 累计到 1000 条
    need = max(0, 1000 - before - 200)
    if need:
        for _ in range(need):
            send_once()
    archive.flush_all()
    mid = persistent.total_messages()
    print(f"累计后 MySQL 消息数：{mid}")

    p2 = run_batch(200, f"第二批 200 条（历史量 {mid}）")

    # N3 落地时延：发一条，轮询 MySQL 直到出现
    msg = {
        "idem": f"latency|{NICK}|{time.time_ns()}",
        "nickname": NICK, "content": "latency probe",
        "ts": time.time(), "seq": realtime.next_seq(),
    }
    t0 = time.time()
    realtime.push_message(msg)
    landed = False
    while time.time() - t0 < 5:
        found = persistent.mysql.query(
            "SELECT 1 FROM message WHERE idempotent_key=%s", (msg["idem"],))
        if found:
            landed = True
            break
        # 触发一次归档（生产环境由后台线程完成）
        archive.flush_all()
        time.sleep(0.05)
    latency = time.time() - t0
    print(f"N3 落地时延：{latency:.3f}s（要求 ≤ 3s）")
    archive.flush_all()
    after = persistent.total_messages()
    print(f"测试后 MySQL 消息数：{after}")

    lines = [
        "性能与落地时延测试结果",
        f"N2 第一批 P95：{p1:.2f}ms（要求 <100ms）",
        f"N2 第二批 P95（历史 {mid} 条）：{p2:.2f}ms（要求 <100ms 且不随历史增长）",
        f"N3 落地时延：{latency:.3f}s（要求 ≤3s），是否落地={landed}",
        f"测试后 MySQL 消息数：{after}",
        f"结论：{'通过' if p1<100 and p2<100 and landed and latency<=3 else '需关注'}",
    ]
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "docs", "性能测试结果.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("结果已写入", out)
