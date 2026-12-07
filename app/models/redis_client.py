"""Redis 客户端单例（redis-py 8.x，显式 protocol=2 兼容 Memurai）。"""
import redis
from .. import config

_client = redis.Redis(
    host=config.REDIS_HOST,
    port=config.REDIS_PORT,
    db=config.REDIS_DB,
    decode_responses=True,
    protocol=2,          # 避免 RESP3 HELLO 告警
    socket_connect_timeout=3,
)


def get_client():
    return _client


def ping() -> bool:
    try:
        return bool(_client.ping())
    except Exception:
        return False
