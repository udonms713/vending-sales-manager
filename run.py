"""ローカルデモの起動。既存データの再生成は行わない。"""
import socket
from datetime import datetime, timedelta

import uvicorn

from app import db
from app.main import app
from demo.seed import JST, seed


def main():
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", 18765))
        except OSError as exc:
            raise SystemExit("ポートを使用できません。既に起動していないか確認してください。") from exc
        if not db.DB_PATH.exists():
            print("サンプルデータを準備しています。")
            seed(datetime.now(JST).date() - timedelta(days=1))
        config = uvicorn.Config(app, host="127.0.0.1", port=18765, proxy_headers=False, access_log=False)
        print("http://127.0.0.1:18765/  終了は Ctrl+C")
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
