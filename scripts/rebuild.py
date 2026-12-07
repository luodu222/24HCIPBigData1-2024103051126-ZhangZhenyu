"""恢复脚本：Redis 被清空后，从 MySQL 重建昵称集合与最近 200 条热消息。

运行：python scripts/rebuild.py
验收判据：重建后与 MySQL 比对差异为 0。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config
from app.services import realtime, persistent
from app.models import redis_keys as K


def rebuild() -> bool:
    print("=== 从 MySQL 重建 Redis ===")

    # 1) 重建昵称占用集合（从 account 全量）
    nicknames = persistent.all_nicknames()
    realtime.reset_names()
    realtime.add_names(nicknames)
    print(f"[1] 昵称集合：写入 {len(nicknames)} 个，Redis 现有 {realtime.names_count()} 个")

    # 2) 重建热消息窗口（最近 200 条）
    rows = persistent.recent_messages_for_backfill(config.BACKFILL_LIMIT)
    realtime.backfill_hot(rows)
    print(f"[2] 热消息窗口：写入 {len(rows)} 条，Redis 现有 {realtime.hot_len()} 条")

    # 3) 对账：差异必须为 0
    db_names = set(persistent.all_nicknames())
    redis_names = set(realtime.get_client().smembers(K.NAMES))
    name_diff = len(db_names ^ redis_names)

    db_recent = persistent.recent_messages_for_backfill(config.BACKFILL_LIMIT)
    db_idems = {m["idem"] for m in db_recent}
    redis_idems = {m["idem"] for m in realtime.read_hot(len(db_recent))}
    msg_diff = len(db_idems ^ redis_idems)

    print(f"[3] 对账：昵称差异={name_diff}，消息差异={msg_diff}")
    if name_diff == 0 and msg_diff == 0:
        print("=== 重建成功，差异为 0 ===")
        return True
    print("=== 重建失败：差异不为 0 ===")
    return False


def simulate_wipe():
    """仅用于演示：清空 Redis 本项目 key（不删 MySQL）。"""
    realtime.clear_all()
    print("已模拟 Redis 清空（本项目 key 全部删除，MySQL 未动）")


if __name__ == "__main__":
    if "--wipe" in sys.argv:
        simulate_wipe()
    ok = rebuild()
    sys.exit(0 if ok else 1)
