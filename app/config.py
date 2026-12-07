"""全局配置：双库连接参数与业务常量。"""
import os

# MySQL（权威持久层）
MYSQL_HOST = os.getenv("CHAT_MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("CHAT_MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("CHAT_MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("CHAT_MYSQL_PASSWORD", "123456")
MYSQL_DB = os.getenv("CHAT_MYSQL_DB", "chat")

# Redis（实时状态层，Memurai 7.2.5）
REDIS_HOST = os.getenv("CHAT_REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.getenv("CHAT_REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("CHAT_REDIS_DB", "0"))

# 业务常量
TOKEN_TTL = 30 * 60        # 令牌 30 分钟过期
SPAM_TTL = 120             # 刷屏判定窗口 120 秒
ONLINE_TIMEOUT = 600       # 10 分钟无活动视为离线
HOT_WINDOW_MAX = 200       # 热消息窗口上限
BACKFILL_LIMIT = 200       # 旁路回填最多 200 条
PAGE_SIZE = 20             # 历史分页每页条数
MAX_CONTENT_LEN = 500      # 单条消息最大字数
NICKNAME_MIN = 1
NICKNAME_MAX = 32
PASSWORD_MIN = 6           # 密码最短长度
PASSWORD_MAX = 64          # 密码最长长度
ARCHIVE_INTERVAL = 0.5     # 归档线程扫描间隔（秒）
ARCHIVE_BATCH = 100        # 每批归档条数

SECRET_KEY = os.getenv("CHAT_SECRET_KEY", "dev-secret-key-change-me")
