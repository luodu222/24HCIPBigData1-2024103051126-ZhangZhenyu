"""持久服务层：账号落库、消息归档、登录审计、历史分页。

本层不参与毫秒级限流判定；唯一性最终由 MySQL 唯一索引裁决。
"""
from datetime import datetime

from pymysql.err import IntegrityError

from .. import config
from ..models import mysql


# ---------- 账号 ----------
def create_account(username: str, password_hash: str) -> bool:
    """注册账号：用户名唯一索引最终裁决，重复注册返回 False。"""
    try:
        mysql.execute(
            """INSERT INTO account (nickname, password_hash, last_login)
               VALUES (%s, %s, NOW())""",
            (username, password_hash),
        )
    except IntegrityError:
        return False
    return True


def get_account(username: str):
    """按用户名取账号（含密码哈希），不存在返回 None。"""
    rows = mysql.query(
        """SELECT id, nickname, password_hash, status
           FROM account WHERE nickname=%s""",
        (username,),
    )
    return rows[0] if rows else None


def touch_login(username: str):
    """登录成功后刷新最近登录时间。"""
    mysql.execute("UPDATE account SET last_login=NOW() WHERE nickname=%s", (username,))


def audit(nickname: str, action: str, ip: str):
    mysql.execute(
        "INSERT INTO audit (nickname, action, ip, ts) VALUES (%s, %s, %s, NOW())",
        (nickname, action, ip),
    )


def all_nicknames():
    return [row["nickname"] for row in mysql.query("SELECT nickname FROM account")]


# ---------- 消息归档 ----------
def archive_messages(messages: list) -> int:
    """批量幂等归档：INSERT IGNORE，幂等键唯一索引丢弃重复。
    返回实际新增条数。
    """
    if not messages:
        return 0
    rows = []
    for m in messages:
        sent_at = m.get("ts") or m.get("t")
        if isinstance(sent_at, (int, float)):
            sent_at = datetime.fromtimestamp(sent_at)
        rows.append((
            m["idem"], m["nickname"], m["content"], sent_at, m["seq"],
        ))
    affected = mysql.executemany(
        """INSERT IGNORE INTO message
           (idempotent_key, nickname, content, sent_at, seq)
           VALUES (%s, %s, %s, %s, %s)""",
        rows,
    )
    # 返回真正写入的行数（重复消息会被唯一索引忽略），用于归档统计
    return affected if isinstance(affected, int) and affected >= 0 else 0


def recent_messages_for_backfill(limit: int = config.BACKFILL_LIMIT):
    """取最近 limit 条，按时间正序返回，供 Redis 热窗口回填。"""
    rows = mysql.query(
        """SELECT idempotent_key, nickname, content, sent_at, seq
           FROM (SELECT * FROM message ORDER BY sent_at DESC, id DESC LIMIT %s) t
           ORDER BY sent_at ASC, id ASC""",
        (limit,),
    )
    return [{
        "idem": r["idempotent_key"],
        "nickname": r["nickname"],
        "content": r["content"],
        "ts": r["sent_at"].timestamp() if hasattr(r["sent_at"], "timestamp") else r["sent_at"],
        "seq": r["seq"],
    } for r in rows]


# ---------- 历史分页 ----------
def history_page(cursor_seq, limit: int = config.PAGE_SIZE):
    """按 seq 游标向前翻页（更早的消息），返回时间正序列表。"""
    if cursor_seq:
        rows = mysql.query(
            """SELECT idempotent_key, nickname, content, sent_at, seq
               FROM (SELECT * FROM message WHERE seq < %s
                     ORDER BY seq DESC LIMIT %s) t
               ORDER BY seq ASC""",
            (cursor_seq, limit),
        )
    else:
        rows = mysql.query(
            """SELECT idempotent_key, nickname, content, sent_at, seq
               FROM (SELECT * FROM message ORDER BY seq DESC LIMIT %s) t
               ORDER BY seq ASC""",
            (limit,),
        )
    out = [{
        "idem": r["idempotent_key"],
        "nickname": r["nickname"],
        "content": r["content"],
        "ts": r["sent_at"].timestamp() if hasattr(r["sent_at"], "timestamp") else r["sent_at"],
        "seq": r["seq"],
    } for r in rows]
    next_cursor = out[0]["seq"] if len(out) == limit else None
    return out, next_cursor


def total_messages() -> int:
    return mysql.query("SELECT COUNT(*) AS c FROM message")[0]["c"]


def ping() -> bool:
    return mysql.ping()
