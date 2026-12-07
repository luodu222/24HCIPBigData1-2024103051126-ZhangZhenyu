"""MySQL 连接封装（权威持久层）。

用 pymysql，短连接 + 自动提交；提供 query/execute 两个原语与事务上下文。
所有 SQL 集中在此，服务层只传参数，不拼业务 SQL（防注入）。
"""
import pymysql
from pymysql.cursors import DictCursor
from .. import config


def _conn():
    """创建短连接。

    每次操作新建连接，避免长连接被 MySQL 主动断开；设置超时，
    保证 MySQL 故障时请求能快速失败，而不是长时间卡住。
    """
    return pymysql.connect(
        host=config.MYSQL_HOST,
        port=config.MYSQL_PORT,
        user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
        connect_timeout=3,   # 建立连接最多 3 秒
        read_timeout=5,      # 单次查询最多 5 秒
        write_timeout=5,     # 单次写入最多 5 秒
    )


def query(sql: str, args=()):
    """返回 dict 列表。"""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql: str, args=()):
    """返回 lastrowid / 影响行数由调用方按需取。"""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            return cur.execute(sql, args)
    finally:
        conn.close()


def executemany(sql: str, rows):
    conn = _conn()
    try:
        with conn.cursor() as cur:
            return cur.executemany(sql, rows)
    finally:
        conn.close()


def ping() -> bool:
    try:
        query("SELECT 1")
        return True
    except Exception:
        return False
