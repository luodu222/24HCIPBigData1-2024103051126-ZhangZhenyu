"""归档机制（Write-Behind）：把 Redis 待归档队列批量、幂等地写入 MySQL。

独立守护线程，定时扫描 PENDING：
  - 批量 LPOP -> INSERT IGNORE -> 幂等键唯一索引丢弃重复
  - 不修改热窗口内容（只读 PENDING）
  - 线程安全、异常不退出，保证归档中断后可自愈
"""
import threading
import time

from . import config
from .services import realtime, persistent

_stop = threading.Event()
_thread = None
stats = {"archived": 0, "batches": 0, "last_error": None}


def _loop():
    while not _stop.is_set():
        try:
            batch = realtime.pop_pending(config.ARCHIVE_BATCH)
            if batch:
                persistent.archive_messages(batch)
                stats["archived"] += len(batch)
                stats["batches"] += 1
                stats["last_error"] = None
            else:
                _stop.wait(config.ARCHIVE_INTERVAL)
        except Exception as exc:      # 归档中断自愈：记录错误，下一轮重试
            stats["last_error"] = repr(exc)
            _stop.wait(1.0)


def start():
    """启动归档线程（幂等，重复调用不重复启动）。"""
    global _thread
    if _thread and _thread.is_alive():
        return _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="archiver", daemon=True)
    _thread.start()
    return _thread


def stop():
    _stop.set()
    if _thread:
        _thread.join(timeout=2)


def flush_all():
    """同步排空待归档队列（测试/退出前调用），返回本轮归档条数。"""
    total = 0
    while realtime.pending_len() > 0:
        batch = realtime.pop_pending(config.ARCHIVE_BATCH)
        if not batch:
            break
        persistent.archive_messages(batch)
        total += len(batch)
    stats["archived"] += total
    return total


def get_stats():
    return dict(stats)
