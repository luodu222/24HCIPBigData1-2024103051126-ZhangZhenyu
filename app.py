"""Flask 应用入口。

启动：python app.py   （默认 http://127.0.0.1:5000）
启动时自动拉起归档线程（Write-Behind）。
"""
from app import create_app

application = create_app()

if __name__ == "__main__":
    application.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
