import os
import tempfile

import pytest

# httpx 0.29 解析 NO_PROXY 里的 "[::1]" 会当成非法端口，测试前先归一化
for _key in ("NO_PROXY", "no_proxy"):
    os.environ[_key] = "127.0.0.1,localhost,::1"

os.environ.setdefault("MUSICDOCK_HOME", tempfile.mkdtemp(prefix="musicdock-test-home-"))
os.environ.setdefault("MUSICDOCK_MUSIC_DIR", tempfile.mkdtemp(prefix="musicdock-test-music-"))

TEST_ADMIN_USERNAME = "admin"
TEST_ADMIN_PASSWORD = "musicdock-test-admin-password"
os.environ["MUSICDOCK_ADMIN_USERNAME"] = TEST_ADMIN_USERNAME
os.environ["MUSICDOCK_ADMIN_PASSWORD"] = TEST_ADMIN_PASSWORD
os.environ["MUSICDOCK_ADMIN_NICKNAME"] = "管理员"
os.environ.pop("MUSICDOCK_COOKIE_SECURE", None)

from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _login_existing_test_clients(request, monkeypatch):
    """旧用例只补登录前置，业务断言保持原样；新鉴权用例自己控制登录态。"""
    if request.path.name == "test_auth.py":
        yield
        return

    original_enter = TestClient.__enter__

    def enter(self):
        result = original_enter(self)
        response = self.post(
            "/api/auth/login",
            json={"username": TEST_ADMIN_USERNAME, "password": TEST_ADMIN_PASSWORD},
        )
        if response.status_code != 200:
            raise AssertionError(f"测试前置登录失败：{response.status_code} {response.text}")
        return result

    monkeypatch.setattr(TestClient, "__enter__", enter)
    yield
