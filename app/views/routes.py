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
    return request.headers.get("X-Forwarded-For", request.remote_addr or "")


# ---------- 登录 ----------
@bp.route("/", methods=["GET"])
def index():
    nickname, _ = _current_user()
    if nickname:
        return redirect(url_for("main.chat"))
    return redirect(url_for("main.login_page"))


@bp.route("/login", methods=["GET"])
def login_page():
    return render_template("login.html", error=None)


@bp.route("/login", methods=["POST"])
def login():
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
    resp.set_cookie("token", token, httponly=True, max_age=config.TOKEN_TTL)
    if degraded:
        resp.set_cookie("degraded", "1", max_age=120)
    return resp


@bp.route("/logout", methods=["POST"])
def logout():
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
    nickname, _ = _current_user()
    if not nickname:
        return redirect(url_for("main.login_page"))
    degraded = request.cookies.get("degraded") == "1"
    return render_template("chat.html", nickname=nickname, degraded=degraded,
                           max_len=config.MAX_CONTENT_LEN, page_size=config.PAGE_SIZE)


# ---------- 发送消息 ----------
@bp.route("/api/send", methods=["POST"])
def api_send():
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
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="未登录"), 401

    cursor = request.args.get("cursor", type=int)
    rows, next_cursor = persistent.history_page(cursor, config.PAGE_SIZE)
    return jsonify(ok=True, messages=rows, next_cursor=next_cursor,
                   has_more=next_cursor is not None)


# ---------- 在线用户 ----------
@bp.route("/api/online")
def api_online():
    nickname, _ = _current_user()
    if not nickname:
        return jsonify(ok=False, error="未登录"), 401

    realtime.sweep_offline()          # 定时清理超时在线
    members = realtime.online_members()
    return jsonify(ok=True, count=len(members), members=members)


# ---------- 降级演示与监控 ----------
@bp.route("/api/health")
def api_health():
    return jsonify(
        redis=realtime.get_client().ping(),
        mysql=persistent.ping(),
        pending=realtime.pending_len(),
        hot_len=realtime.hot_len(),
    )
