"""Настройки gunicorn: один воркер, потоков не меньше, чем участников (иначе лишние не подключатся)."""
import runpy
from pathlib import Path

CONF = Path(__file__).resolve().parents[2] / "gunicorn.conf.py"


def load(monkeypatch, **env):
    for key in ("WEB_THREADS", "MAX_PLAYERS_PER_ROOM", "PORT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return runpy.run_path(str(CONF))


def test_single_worker_threads_follow_player_limit(monkeypatch):
    conf = load(monkeypatch)
    assert conf["workers"] == 1 and conf["worker_class"] == "gthread" and conf["threads"] == 150
    assert load(monkeypatch, MAX_PLAYERS_PER_ROOM="300")["threads"] == 350
    assert load(monkeypatch, WEB_THREADS="80")["threads"] == 80
    assert load(monkeypatch, PORT="10000")["bind"] == "0.0.0.0:10000"
