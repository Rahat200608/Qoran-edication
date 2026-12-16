"""Точка входа Quran Quest.

Локально: python run.py. На сервере (Railway или Render): gunicorn -c gunicorn.conf.py run:app
"""
import os

from dotenv import load_dotenv

load_dotenv()

from app import create_app, socketio  # noqa: E402

app = create_app(os.environ.get("FLASK_CONFIG", "development"))

if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5000"))
    # Отладчик Werkzeug не включаем при доступе из локальной сети
    socketio.run(app, host=host, port=port, debug=False, allow_unsafe_werkzeug=True)
