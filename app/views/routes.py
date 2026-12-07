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
from ..services import auth, realtime, persistent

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
    """登录页；registered=1 表示刚注册成功。"""
    registered = request.args.get("registered") == "1"
    return render_template("login.html", error=None, registered=registered)


@bp.route("/register", methods=["GET"])
def register_page():
    """注册页。"""
    return render_template("register.html", error=None)


@bp.route("/register", methods=["POST"])
def register():
    """注册：校验用户名/密码 -> 密码哈希落库 -> 同步 Redis 用户名集合。"""
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    confirm = request.form.get("confirm") or ""

    if not (config.NICKNAME_MIN <= len(username) <= config.NICKNAME_MAX):
        return render_template("register.html", error="用户名需 1 至 32 位字符"), 400
    if not (config.PASSWORD_MIN <= len(password) <= config.PASSWORD_MAX):
        return render_template(
            "register.html",
            error=f"密码需 {config.PASSWORD_MIN} 至 {config.PASSWORD_MAX} 位"), 400
    if password != confirm:
        return render_template("register.html", error="两次输入的密码不一致"), 400

    try:
        created = persistent.create_account(username, auth.hash_password(password))
    except Exception:
        return render_template("register.html", error="注册服务暂时不可用，请稍后再试"), 503
    if not created:
        return render_template("register.html", error="用户名已存在，请换一个"), 409

    try:
        realtime.add_names([username])   # 同步缓存；Redis 故障也不影响注册结果
    except Exception:
        pass
    return redirect(url_for("main.login_page", registered=1))


@bp.route("/login", methods=["POST"])
def login():
    """登录：校验用户名/密码 -> 签发令牌 -> 刷新登录时间与审计。"""
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    if not username or not password:
        return render_template("login.html", error="请输入用户名和密码"), 400

    try:
        account = persistent.get_account(username)
    except Exception:
        return render_template("login.html", error="登录服务暂时不可用，请稍后再试"), 503

    # 统一返回“用户名或密码错误”，避免暴露账号是否存在
    if not account or not auth.verify_password(password, account["password_hash"]):
        return render_template("login.html", error="用户名或密码错误"), 401
    if account["status"] != 1:
        return render_template("login.html", error="账号已被禁用"), 403

    token = realtime.issue_token(username)
    try:
        realtime.add_names([username])
    except Exception:
        pass
    realtime.mark_online(username)

    # 最近登录时间与审计失败不影响本次登录，仅提示降级
    degraded = False
    try:
        persistent.touch_login(username)
        persistent.audit(username, "login", _client_ip())
    except Exception:
        degraded = True

    resp = make_response(redirect(url_for("main.chat")))
    # Cookie 只保存随机令牌，不保存用户名；httponly 防脚本读取，samesite 降低 CSRF 风险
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
