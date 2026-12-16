"""Боевой режим: сервер не запускается без секретов, базы PostgreSQL и хранилища изображений."""
import pytest

from app import create_app

GOOD = {"SECRET_KEY": "x" * 40, "DATABASE": "postgresql://u:p@db.example/neondb",
        "CLOUDINARY_URL": "cloudinary://k:s@demo", "ADMIN_USERNAME": "", "ADMIN_PASSWORD": ""}


@pytest.mark.parametrize("override,message", [
    ({"SECRET_KEY": ""}, "SECRET_KEY"),
    ({"SECRET_KEY": "dev-insecure-secret-change-me"}, "SECRET_KEY"),
    ({"DATABASE": ""}, "DATABASE_URL"),
    ({"DATABASE": "instance/eduquest.db"}, "DATABASE_URL"),
    ({"CLOUDINARY_URL": ""}, "CLOUDINARY_URL"),
    ({"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "admin12345"}, "ADMIN_PASSWORD"),
])
def test_production_refuses_to_start(override, message):
    with pytest.raises(RuntimeError, match=message):
        create_app("production", {**GOOD, **override})


def test_production_config_checks_pass():
    from config import production_problems
    assert production_problems(GOOD) == []


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200 and response.get_json() == {"status": "ok"}


def test_proxy_headers_give_https_urls(database, tmp_path):
    """За прокси Render ссылки (в том числе для QR-кода) строятся с https и настоящим доменом."""
    from flask import request
    app = create_app("testing", {"DATABASE": database, "UPLOAD_FOLDER": str(tmp_path), "TRUST_PROXY": True})
    app.add_url_rule("/_where", "where", lambda: request.host_url)
    response = app.test_client().get("/_where", headers={"X-Forwarded-Proto": "https",
                                                        "X-Forwarded-Host": "ecoquest.onrender.com"})
    assert response.get_data(as_text=True) == "https://ecoquest.onrender.com/"
