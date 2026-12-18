"""登录、会话与管理员用户管理的接口测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from musicdock import config
from musicdock.api import create_app
from musicdock.auth import COOKIE_NAME
from musicdock.library import Library

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "admin-pass-123"
USER_PASSWORD = "user-pass-123"
NEW_PASSWORD = "new-pass-456"


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "library.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setenv("MUSICDOCK_ADMIN_USERNAME", ADMIN_USERNAME)
    monkeypatch.setenv("MUSICDOCK_ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("MUSICDOCK_ADMIN_NICKNAME", "管理员")
    monkeypatch.delenv("MUSICDOCK_COOKIE_SECURE", raising=False)
    return path


@pytest.fixture
def app(db_path: Path):
    return create_app()


def login(client: TestClient, username: str = ADMIN_USERNAME, password: str = ADMIN_PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


@pytest.fixture
def admin_client(app):
    with TestClient(app) as client:
        response = login(client)
        assert response.status_code == 200
        yield client


def test_seed_admin_login_me_and_cookie_flags(app):
    with TestClient(app) as client:
        status = client.get("/api/auth/status")
        assert status.status_code == 200
        assert status.json() == {"initialized": True, "message": None}

        response = login(client)
        assert response.status_code == 200
        assert response.json() == {
            "username": ADMIN_USERNAME,
            "nickname": "管理员",
            "role": "admin",
        }
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Path=/" in cookie
        assert "Max-Age=604800" in cookie
        assert "Secure" not in cookie

        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == ADMIN_USERNAME


def test_cookie_secure_flag_is_opt_in(app, monkeypatch):
    monkeypatch.setenv("MUSICDOCK_COOKIE_SECURE", "1")
    with TestClient(app) as client:
        response = login(client)
        assert response.status_code == 200
        assert "Secure" in response.headers["set-cookie"]


def test_missing_admin_env_does_not_create_admin(app, db_path, monkeypatch):
    for name in (
        "MUSICDOCK_ADMIN_USERNAME",
        "MUSICDOCK_ADMIN_PASSWORD",
        "MUSICDOCK_ADMIN_NICKNAME",
    ):
        monkeypatch.delenv(name, raising=False)
    app = create_app()
    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        assert status["initialized"] is False
        assert "MUSICDOCK_ADMIN_PASSWORD" in status["message"]
        assert login(client).status_code == 401
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_short_admin_password_is_not_seeded(db_path, monkeypatch):
    monkeypatch.setenv("MUSICDOCK_ADMIN_PASSWORD", "short")
    app = create_app()
    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        assert status["initialized"] is False
        assert "至少需要 8 位" in status["message"]
        assert login(client, password="short").status_code == 401


def test_wrong_password_and_unknown_user_are_same_401(app):
    with TestClient(app) as client:
        wrong = login(client, password="wrong-password")
        unknown = login(client, "nobody", "whatever-password")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["detail"] == unknown.json()["detail"]


def test_logout_invalidates_old_cookie(app):
    with TestClient(app) as client:
        assert login(client).status_code == 200
        token = client.cookies.get(COOKIE_NAME)
        assert token
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401
        client.cookies.set(COOKIE_NAME, token)
        assert client.get("/api/auth/me").status_code == 401


def test_session_survives_app_restart(app):
    with TestClient(app) as client:
        assert login(client).status_code == 200
        token = client.cookies.get(COOKIE_NAME)
    assert token
    restarted = create_app()
    with TestClient(restarted) as client:
        client.cookies.set(COOKIE_NAME, token)
        assert client.get("/api/auth/me").status_code == 200


def test_password_is_hashed_and_never_returned(app, db_path):
    with TestClient(app) as client:
        response = login(client)
        assert ADMIN_PASSWORD not in response.text
        assert "password" not in response.text.lower()
        with sqlite3.connect(db_path) as conn:
            stored = conn.execute(
                "SELECT password_hash FROM users WHERE username = ?", (ADMIN_USERNAME,)
            ).fetchone()[0]
        assert stored.startswith("scrypt$")
        assert ADMIN_PASSWORD not in stored
        assert ADMIN_PASSWORD.encode() not in Path(db_path).read_bytes()
        assert client.post(
            "/api/admin/users",
            json={"username": "u1", "nickname": "小一", "password": USER_PASSWORD},
        ).status_code == 201
        users = client.get("/api/admin/users").text
        assert "password" not in users.lower()
        assert "scrypt$" not in users


def test_anonymous_business_apis_are_401_and_login_page_is_200(app):
    with TestClient(app) as client:
        for path in (
            "/api/settings",
            "/api/library",
            "/api/search?q=x",
            "/api/events",
            "/api/downloads",
            "/api/auth/me",
            "/api/admin/users",
        ):
            assert client.get(path).status_code == 401, path
        home = client.get("/")
        assert home.status_code == 200
        assert 'type="password"' in home.text
        assert "MusicDock" in home.text
        assert client.get("/login").status_code == 200
        assert client.get("/static/app.js").status_code == 401
        assert client.get("/static/login.js").status_code == 200
        assert client.get("/static/login.css").status_code == 200


def test_health_is_public_but_minimal(app):
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        payload = response.json()
        assert set(payload) == {"app", "app_cn", "version", "sources"}
        assert "music_dir" not in payload
        assert "library" not in payload


def test_api_docs_are_closed(app):
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert login(client).status_code == 200
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_authenticated_login_redirects_to_home(app):
    with TestClient(app) as client:
        assert login(client).status_code == 200
        response = client.get("/login", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"] == "/"
        home = client.get("/")
        assert home.status_code == 200
        assert "登录音乐坞" not in home.text


def test_admin_can_create_list_and_normal_user_cannot_manage(admin_client):
    created = admin_client.post(
        "/api/admin/users",
        json={"username": "u1", "nickname": "小一", "password": USER_PASSWORD},
    )
    assert created.status_code == 201
    assert created.json()["role"] == "user"
    assert "password" not in created.text.lower()

    users = admin_client.get("/api/admin/users").json()["users"]
    assert any(
        user == {"id": created.json()["id"], "username": "u1", "nickname": "小一", "role": "user"}
        for user in users
    )
    assert admin_client.post("/api/auth/logout").status_code == 200
    assert login(admin_client, "u1", USER_PASSWORD).status_code == 200
    assert admin_client.get("/api/admin/users").status_code == 403
    assert admin_client.get("/api/settings").status_code == 200


def test_duplicate_username_is_case_insensitive(admin_client):
    first = admin_client.post(
        "/api/admin/users",
        json={"username": "Alice", "nickname": "爱丽丝", "password": USER_PASSWORD},
    )
    assert first.status_code == 201
    duplicate = admin_client.post(
        "/api/admin/users",
        json={"username": "alice", "nickname": "另一个", "password": USER_PASSWORD},
    )
    assert duplicate.status_code == 409
    assert "已存在" in duplicate.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        {"username": "", "nickname": "空名", "password": USER_PASSWORD},
        {"username": "u1", "nickname": "", "password": USER_PASSWORD},
        {"username": "u1", "nickname": "小一", "password": "short"},
    ],
)
def test_invalid_user_input_is_400(admin_client, payload):
    response = admin_client.post("/api/admin/users", json=payload)
    assert response.status_code == 400


def test_role_field_cannot_escalate(admin_client):
    created = admin_client.post(
        "/api/admin/users",
        json={
            "username": "roleprobe",
            "nickname": "探针",
            "password": USER_PASSWORD,
            "role": "admin",
        },
    )
    assert created.status_code == 201
    assert created.json()["role"] == "user"
    assert admin_client.post("/api/auth/logout").status_code == 200
    assert login(admin_client, "roleprobe", USER_PASSWORD).status_code == 200
    assert admin_client.get("/api/admin/users").status_code == 403


def test_admin_update_nickname_password_and_old_session(app):
    with TestClient(app) as client:
        assert login(client).status_code == 200
        created = client.post(
            "/api/admin/users",
            json={"username": "u1", "nickname": "小一", "password": USER_PASSWORD},
        )
        assert created.status_code == 201
        assert login(client, "u1", USER_PASSWORD).status_code == 200
        old_token = client.cookies.get(COOKIE_NAME)
        assert old_token
        assert client.post("/api/auth/logout").status_code == 200
        assert login(client).status_code == 200

        updated = client.patch(
            "/api/admin/users/u1",
            json={"nickname": "小明", "password": NEW_PASSWORD},
        )
        assert updated.status_code == 200
        assert updated.json()["nickname"] == "小明"
        assert "password" not in updated.text.lower()
        users = client.get("/api/admin/users").json()["users"]
        assert next(user for user in users if user["username"] == "u1")["nickname"] == "小明"

        client.cookies.set(COOKIE_NAME, old_token)
        assert client.get("/api/auth/me").status_code == 401
        client.cookies.clear()
        assert login(client, "u1", USER_PASSWORD).status_code == 401
        assert login(client, "u1", NEW_PASSWORD).status_code == 200
        assert client.get("/api/auth/me").json()["nickname"] == "小明"


def test_admin_can_update_own_nickname_and_password(app):
    with TestClient(app) as client:
        assert login(client).status_code == 200
        old_token = client.cookies.get(COOKIE_NAME)
        assert old_token
        updated = client.patch(
            "/api/admin/users/admin",
            json={"nickname": "大管理员", "password": NEW_PASSWORD},
        )
        assert updated.status_code == 200
        assert updated.json()["nickname"] == "大管理员"
        assert client.get("/api/auth/me").status_code == 401
        client.cookies.set(COOKIE_NAME, old_token)
        assert client.get("/api/auth/me").status_code == 401
        client.cookies.clear()
        assert login(client, password=ADMIN_PASSWORD).status_code == 401
        assert login(client, password=NEW_PASSWORD).status_code == 200
        assert client.get("/api/auth/me").json()["nickname"] == "大管理员"


def test_patch_requires_a_real_change(admin_client):
    admin_client.post(
        "/api/admin/users",
        json={"username": "u1", "nickname": "小一", "password": USER_PASSWORD},
    )
    assert admin_client.patch("/api/admin/users/u1", json={}).status_code == 400
    assert admin_client.patch("/api/admin/users/u1", json={"password": ""}).status_code == 400
    assert admin_client.patch("/api/admin/users/u1", json={"nickname": ""}).status_code == 400
    assert admin_client.patch("/api/admin/users/missing", json={"nickname": "x"}).status_code == 404


def test_seed_env_is_ignored_after_users_exist(app, monkeypatch):
    with TestClient(app) as client:
        assert login(client).status_code == 200
    monkeypatch.setenv("MUSICDOCK_ADMIN_PASSWORD", "another-pass-789")
    restarted = create_app()
    with TestClient(restarted) as client:
        assert login(client, password="another-pass-789").status_code == 401
        assert login(client).status_code == 200


def test_existing_library_data_survives_auth_migration(db_path):
    library = Library(db_path)
    audio = db_path.parent / "song.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 997)
    item = library.add(
        uid="test:migration",
        source="netease",
        source_id="1",
        title="旧曲",
        artists=["旧歌手"],
        album="",
        quality="320k",
        ext="mp3",
        path=audio,
        size=1000,
        duration=3,
        cover_url="",
        provider="单元测试",
        lyrics=False,
    )
    library.save_settings({"concurrency": "3"})

    app = create_app()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        data = client.get("/api/library").json()
        assert data["stats"]["count"] == 1
        assert data["items"][0]["id"] == item["id"]
        assert client.get("/api/settings").json()["concurrency"] == 3
