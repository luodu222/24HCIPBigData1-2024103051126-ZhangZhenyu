"""实时服务层：昵称占位、令牌、热窗口、刷屏判定、在线集合与心跳。

硬性约束：
  - 一切"判断 + 写入"用单条 Redis 命令完成（SADD / SET NX EX / EXPIRE）。
  - 本层不落库、不做历史分页。
"""
import hashlib
import json
import secrets
import time

from .. import config
from ..models import redis_keys as K
from ..models.redis_client import get_client

r = get_client()


# ---------- 登录与令牌 ----------
def try_claim_nickname(nickname: str) -> bool:
    """昵称占位：SADD 返回 1 表示成功，0 表示已被占用。原子判断+写入。"""
    return bool(r.sadd(K.NAMES, nickname))


def issue_token(nickname: str) -> str:
    """签发令牌并写入 Redis（带 TTL）。"""
    token = secrets.token_urlsafe(24)
    r.setex(K.token_key(token), config.TOKEN_TTL, nickname)
    return token


def validate_token(token: str):
    """校验令牌，返回昵称或 None；同时续期（滑动窗口）。"""
    if not token:
        return None
    key = K.token_key(token)
    nickname = r.get(key)
    if nickname is None:
        return None
    r.expire(key, config.TOKEN_TTL)   # 续期 30 分钟
    return nickname


def revoke_token(token: str):
    if token:
        r.delete(K.token_key(token))


# ---------- 刷屏判定 ----------
def content_hash(content: str) -> str:
    return hashlib.md5(content.encode("utf-8")).hexdigest()


def check_spam(nickname: str, content: str):
    """返回剩余秒数（>0 表示拒绝并提示），0 表示放行。
    SET NX EX 单条命令同时完成存在性判定 + 占位，保证并发下仅一个请求放行。
    """
    key = K.spam_key(nickname, content_hash(content))
    # NX：仅当 key 不存在时设置成功，成功即放行
    if r.set(key, "1", ex=config.SPAM_TTL, nx=True):
        return 0
    # 占位失败说明已有相同内容，读取剩余 TTL 用于提示
    ttl = r.ttl(key)
    return ttl if isinstance(ttl, int) and ttl > 0 else 1


# ---------- 热消息窗口 ----------
def next_seq() -> int:
    return int(r.incr(K.SEQ))


def push_message(msg: dict):
    """写入热窗口并把消息送入待归档队列，裁剪至 200 条。
    LPUSH + LTRIM + RPUSH 用管道一次发出，保证控长。
    """
    payload = json.dumps(msg, ensure_ascii=False)
    pipe = r.pipeline()
    pipe.lpush(K.HOT, payload)
    pipe.ltrim(K.HOT, 0, config.HOT_WINDOW_MAX - 1)
    pipe.rpush(K.PENDING, payload)
    pipe.execute()


def read_hot(limit: int):
    """从热窗口读最近 limit 条（LRANGE），返回 dict 列表（时间正序）。"""
    raw = r.lrange(K.HOT, 0, limit - 1)
    msgs = [json.loads(x) for x in raw]
    return list(reversed(msgs))


def backfill_hot(messages: list):
    """旁路回源回填：只写最近 200 条，逆序 RPUSH 保持时间正序。"""
    pipe = r.pipeline()
    pipe.delete(K.HOT)
    for msg in reversed(messages):     # messages 为正序
        pipe.rpush(K.HOT, json.dumps(msg, ensure_ascii=False))
    pipe.ltrim(K.HOT, 0, config.HOT_WINDOW_MAX - 1)
    pipe.execute()


def hot_len() -> int:
    return r.llen(K.HOT)


def is_hot_empty() -> bool:
    return r.llen(K.HOT) == 0


# ---------- 在线与心跳 ----------
def mark_online(nickname: str):
    pipe = r.pipeline()
    pipe.sadd(K.ONLINE, nickname)
    pipe.hset(K.ACTIVE, nickname, time.time())
    pipe.execute()


def heartbeat(nickname: str):
    r.hset(K.ACTIVE, nickname, time.time())


def mark_offline(nickname: str):
    pipe = r.pipeline()
    pipe.srem(K.ONLINE, nickname)
    pipe.hdel(K.ACTIVE, nickname)
    pipe.execute()


def online_members():
    return sorted(r.smembers(K.ONLINE))


def online_count() -> int:
    return r.scard(K.ONLINE)


def sweep_offline():
    """扫描活跃时间映射，超过 10 分钟无活动则清理在线状态。
    返回被清理的昵称列表（用于审计）。
    """
    now = time.time()
    expired = []
    for nick, ts in r.hgetall(K.ACTIVE).items():
        try:
            if now - float(ts) > config.ONLINE_TIMEOUT:
                expired.append(nick)
        except (TypeError, ValueError):
            expired.append(nick)
    if expired:
        pipe = r.pipeline()
        for nick in expired:
            pipe.srem(K.ONLINE, nick)
            pipe.hdel(K.ACTIVE, nick)
        pipe.execute()
    return expired


# ---------- 归档队列（供 archive.py 消费） ----------
def pop_pending(limit: int):
    """从待归档队列取一批（LPOP 批量），返回 dict 列表。"""
    pipe = r.pipeline()
    for _ in range(limit):
        pipe.lpop(K.PENDING)
    raw = pipe.execute()
    return [json.loads(x) for x in raw if x]


def pending_len() -> int:
    return r.llen(K.PENDING)


# ---------- 恢复用 ----------
def reset_names():
    r.delete(K.NAMES)


def add_names(nicknames):
    if nicknames:
        r.sadd(K.NAMES, *nicknames)


def names_count() -> int:
    return r.scard(K.NAMES)


def clear_all():
    """清空本项目所有 key（恢复脚本用）。"""
    keys = [K.NAMES, K.HOT, K.ONLINE, K.ACTIVE, K.PENDING, K.SEQ, K.ARCHIVE_CURSOR]
    keys += [k for k in r.scan_iter(match=f"{K.PREFIX}:token:*")]
    keys += [k for k in r.scan_iter(match=f"{K.PREFIX}:spam:*")]
    if keys:
        r.delete(*keys)
