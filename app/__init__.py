"""聊天室应用包。"""
from flask import Flask

from . import config, archive
from .views.routes import bp


def create_app():
    app = Flask(__name__)
    app.secret_key = config.SECRET_KEY
    app.register_blueprint(bp)
    # 启动归档线程（Write-Behind 落库），daemon 随进程退出
    archive.start()
    return app
