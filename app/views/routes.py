"""视图层：页面渲染、Cookie 下发/读取、表单提示。

硬性约束 A1：本文件不出现任何 redis / mysql 客户端调用，所有读写经由服务层。
"""
import time
import uuid

from flask import (
    Blueprint, request, render_template, redirect, url_for,
    jsonify, make_response,
)

from .. import config
from ..services import realtime, persistent

bp = Blueprint("main", __name__)


def _current_user():
    """从 Cookie 取令牌 -> 服务层校验，返回 (nickname, token)。"""
    token = request.cookies.get("token", "")
    nickname = realtime.validate_token(token)
    return nickname, token


def _client_ip():
    """取客户端 IP：优先反向代理头，便于审计记录真实来源。"""
    return request.headers.get("X-Forwarded-For", request.remote_addr or "")


# ---------- 登录 ----------
@bp.route("/", methods=["GET"])
def index():
    """根路径：已登录进聊天室，否则跳登录页。"""
    nickname, _ = _current_user()
    if nickname:
        return redirect(url_for("main.chat"))
    return redirect(url_for("main.login_page"))


@bp.route("/login", methods=["GET"])
def login_page():
    """登录页。"""
    return render_template("login.html", error=None)


@bp.route("/login", methods=["POST"])
def login():
    """登录：SADD 原子占位昵称 -> 签发令牌 -> 账号落库与审计。"""
    nickname = (request.form.get("nickname") or "").strip()
    if not (config.NICKNAME_MIN <= len(nickname) <= config.NICKNAME_MAX):
        return render_template("login.html", error="昵称需 1 至 32 位字符"), 400

    # 原子去重：SADD 单条命令判定 + 占位
    if not realtime.try_claim_nickname(nickname):
        return render_template("login.html", error="昵称已被占用，请换一个"), 409

    token = realtime.issue_token(nickname)
    realtime.mark_online(nickname)

    # 持久层落库 + 审计；MySQL 不可用时降级放行并提示
    degraded = False
    try:
        persistent.upsert_account(nickname)
        persistent.audit(nickname, "login", _client_ip())
    except Exception:
        degraded = True

    resp = make_response(redirect(url_for("main.chat")))
    # Cookie 只保存随机令牌，不保存昵称；httponly 防脚本读取，samesite 降低 CSRF 风险
    resp.set_cookie("token", token, httponly=True, samesite="Lax",
                    max_age=config.TOKEN_TTL)
    if degraded:
        resp.set_cookie("degraded", "1", max_age=120)
    return resp


@bp.route("/logout", methods=["POST"])
def logout():
    """登出：清理在线状态与令牌，删除 Cookie，并记录审计。"""
    nickname, token = _current_user()
    if nickname:
        realtime.mark_offline(nickname)
        try:
            persistent.audit(nickname, "logout", _client_ip())
        except Exception:
            pass
    realtime.revoke_token(token)
    resp = make_response(redirect(url_for("main.login_page")))
    resp.delete_cookie("token")
    resp.delete_cookie("degraded")
    return resp


@bp.route("/chat")
def chat():
    """聊天室页面：无有效令牌时跳回登录页。"""
    nickname, _ = _current_user()
    if not nickname:
        return redirect(url_for("main.login_page"))
    degraded = request.cookies.get("degraded") == "1"
    return render_template("chat.html", nickname=nickname, degraded=degraded,
                           max_len=config.MAX_CONTENT_LEN, page_size=config.PAGE_SIZE)


# ---------- 发送消息 ----------
@bp.route("/api/send", methods=["POST"])
def api_send():
    """发送消息：长度校验 -> 刷屏判定 -> 写热窗口/待归档队列后立即返回。"""
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="登录已过期，请重新登录"), 401

    content = (request.form.get("content") or "").strip()
    if not content:
        return jsonify(ok=False, error="消息不能为空"), 400
    if len(content) > config.MAX_CONTENT_LEN:
        return jsonify(ok=False, error=f"消息不能超过 {config.MAX_CONTENT_LEN} 字"), 400

    # 刷屏判定：原子占位，返回剩余秒数
    remaining = realtime.check_spam(nickname, content)
    if remaining > 0:
        return jsonify(ok=False, error=f"请勿重复发送，剩余 {remaining} 秒"), 429

    realtime.heartbeat(nickname)
    msg = {
        "idem": f"{nickname}|{uuid.uuid4().hex}",   # 幂等键，与 MySQL 唯一索引共用
        "nickname": nickname,
        "content": content,
        "ts": time.time(),
        "seq": realtime.next_seq(),
    }
    realtime.push_message(msg)
    return jsonify(ok=True, seq=msg["seq"])   # 只写 Redis，立即返回


# ---------- 读热消息（旁路缓存） ----------
@bp.route("/api/messages")
def api_messages():
    """读最近消息：优先 Redis 热窗口，为空时回源 MySQL 最近 200 条。"""
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="未登录"), 401

    msgs = realtime.read_hot(20)
    source = "redis"
    if not msgs:
        # 未命中 -> 回源 MySQL，只回填最近 200 条；MySQL 不可用时降级为空列表
        try:
            rows = persistent.recent_messages_for_backfill(config.BACKFILL_LIMIT)
        except Exception:
            rows = []
            source = "mysql-unavailable"
        if rows:
            realtime.backfill_hot(rows)
            msgs = realtime.read_hot(20)
            source = "mysql-backfill"
    return jsonify(ok=True, messages=msgs, source=source)


# ---------- 读历史消息（走 MySQL，游标分页） ----------
@bp.route("/api/history")
def api_history():
    """历史消息：MySQL 游标分页，cursor 为上一页最早一条的 seq。"""
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="未登录"), 401

    cursor = request.args.get("cursor", type=int)
    try:
        rows, next_cursor = persistent.history_page(cursor, config.PAGE_SIZE)
    except Exception:
        # 持久层不可用时只影响历史翻页，实时聊天仍可用
        return jsonify(ok=False, error="历史消息暂时不可用，请稍后重试"), 503
    return jsonify(ok=True, messages=rows, next_cursor=next_cursor,
                   has_more=next_cursor is not None)


# ---------- 在线用户 ----------
@bp.route("/api/online")
def api_online():
    """在线用户：先清理超时成员，再返回人数与昵称列表。"""
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="未登录"), 401

    try:
        realtime.sweep_offline()          # 定时清理超时在线
        members = realtime.online_members()
    except Exception:
        return jsonify(ok=False, error="在线状态暂时不可用"), 503
    return jsonify(ok=True, count=len(members), members=members)


# ---------- 降级演示与监控 ----------
@bp.route("/api/health")
def api_health():
    """健康检查：Redis/MySQL 连通性、待归档条数、热窗口长度。"""
    try:
        redis_ok = bool(realtime.get_client().ping())
        pending = realtime.pending_len()
        hot_len = realtime.hot_len()
    except Exception:
        redis_ok, pending, hot_len = False, -1, -1
    return jsonify(
        redis=redis_ok,
        mysql=persistent.ping(),
        pending=pending,
        hot_len=hot_len,
    )
