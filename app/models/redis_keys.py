"""Redis key 统一命名（前缀 chat:），集中登记，避免散落魔法字符串。

六类 key：
  1. 昵称占用集合  Set     不过期      可从账号表重建
  2. 会话令牌      String  TTL 30min   不可重建（重登）
  3. 热消息窗口    List    LTRIM 200   可从消息表重建
  4. 在线集合      Set     定时清理    易失
  5. 活跃时间映射  Hash    定时清理    易失
  6. 刷屏限制标记  String  TTL 120s    不需要
  7. 归档游标      String  不设过期    可重建（见下）
"""
PREFIX = "chat"

# 六类核心 key
NAMES = f"{PREFIX}:names"          # Set：昵称原子去重
HOT = f"{PREFIX}:hot"              # List：热消息窗口（最近 200 条）
ONLINE = f"{PREFIX}:online"        # Set：在线成员
ACTIVE = f"{PREFIX}:active"        # Hash：昵称 -> 最近活跃时间戳

# 辅助 key（带变量部分）
def token_key(token: str) -> str:
    return f"{PREFIX}:token:{token}"


def spam_key(nickname: str, content_hash: str) -> str:
    return f"{PREFIX}:spam:{nickname}:{content_hash}"


# 归档机制：待归档队列（List）与已归档游标（String）
# 发送时消息同时进 HOT 与 PENDING；归档 Worker 从 PENDING 消费并落 MySQL，
# 用幂等键唯一索引保证重复消费被丢弃。
PENDING = f"{PREFIX}:pending"      # List：待归档消息 JSON
ARCHIVE_CURSOR = f"{PREFIX}:archive_cursor"  # String：上次归档到的 seq
SEQ = f"{PREFIX}:seq"              # String：全局消息序号（主键游标）
