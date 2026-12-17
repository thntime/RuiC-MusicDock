"""无桌面 Docker 的目录面板后端与能力判断测试（不联网）。"""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from musicdock import api as api_module
from musicdock.api import create_app
from musicdock.platform_utils import folder_mode


def test_folder_mode_auto_and_override(monkeypatch):
    for key in ("MUSICDOCK_FOLDER_MODE", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("musicdock.platform_utils.shutil.which", lambda name: None)
    assert folder_mode("linux") == "browser"

    monkeypatch.setenv("DISPLAY", ":99")
    assert folder_mode("linux") == "browser"
    monkeypatch.setattr(
        "musicdock.platform_utils.shutil.which", lambda name: "/usr/bin/xdg-open"
    )
    assert folder_mode("linux") == "native"
    assert folder_mode("win32") == "native"

    monkeypatch.setenv("MUSICDOCK_FOLDER_MODE", "browser")
    assert folder_mode("win32") == "browser"
    monkeypatch.setenv("MUSICDOCK_FOLDER_MODE", "native")
    assert folder_mode("linux") == "native"


def test_open_folder_browser_payload(monkeypatch, tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    (root / "hello.mp3").write_bytes(b"ID3" + b"\x00" * 7)
    (root / "subdir").mkdir()
    monkeypatch.setenv("MUSICDOCK_FOLDER_MODE", "browser")
    monkeypatch.setenv("MUSICDOCK_HOST_MUSIC_DIR", "/host/music")
    monkeypatch.setattr(api_module, "MUSIC_DIR", root)
    monkeypatch.setattr(api_module, "open_folder", lambda path: (_ for _ in ()).throw(AssertionError("不应调用 open_folder")))

    app = create_app()
    with TestClient(app) as client:
        original = app.state.library.settings()
        try:
            app.state.library.save_settings({"save_dir": str(root)})
            response = client.post("/api/open-folder", json={})
        finally:
            app.state.library.save_settings({"save_dir": original["save_dir"]})

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "browser"
    assert payload["path"] == str(root)
    assert Path(payload["host_path"]) == Path("/host/music")
    assert [entry["name"] for entry in payload["entries"]] == ["hello.mp3"]
    assert payload["entries"][0]["size"] == 10
    assert isinstance(payload["entries"][0]["mtime"], int)


def test_open_folder_native_still_calls_old_helper(monkeypatch, tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    called = []
    monkeypatch.setenv("MUSICDOCK_FOLDER_MODE", "native")
    monkeypatch.setattr(api_module, "open_folder", called.append)

    app = create_app()
    with TestClient(app) as client:
        original = app.state.library.settings()
        try:
            app.state.library.save_settings({"save_dir": str(root)})
            response = client.post("/api/open-folder", json={})
        finally:
            app.state.library.save_settings({"save_dir": original["save_dir"]})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "path": str(root)}
    assert called == [root]


def test_library_reveal_browser_payload(monkeypatch, tmp_path):
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3" + b"\x00" * 7)
    monkeypatch.setenv("MUSICDOCK_FOLDER_MODE", "browser")
    monkeypatch.setattr(api_module, "reveal_path", lambda path: (_ for _ in ()).throw(AssertionError("不应调用 reveal_path")))

    app = create_app()
    with TestClient(app) as client:
        item = app.state.library.add(
            uid=f"test:{uuid.uuid4().hex}",
            source="netease",
            source_id="1",
            title="测试曲目",
            artists=["测试歌手"],
            album="",
            quality="320k",
            ext="mp3",
            path=song,
            size=song.stat().st_size,
            duration=3,
            cover_url="",
            provider="单元测试",
            lyrics=False,
        )
        try:
            response = client.post(f"/api/library/{item['id']}/reveal", json={})
        finally:
            app.state.library.delete(item["id"])

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "browser"
    assert payload["path"] == str(tmp_path)
    assert payload["highlight"] == "song.mp3"
    assert "song.mp3" in [entry["name"] for entry in payload["entries"]]


def test_folder_file_download_and_range(monkeypatch, tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    (root / "hello.txt").write_bytes(b"0123456789")

    app = create_app()
    with TestClient(app) as client:
        original = app.state.library.settings()
        try:
            app.state.library.save_settings({"save_dir": str(root)})
            full = client.get("/api/folder/file", params={"name": "hello.txt"})
            ranged = client.get(
                "/api/folder/file",
                params={"name": "hello.txt"},
                headers={"Range": "bytes=2-5"},
            )
        finally:
            app.state.library.save_settings({"save_dir": original["save_dir"]})

    assert full.status_code == 200
    assert full.content == b"0123456789"
    assert ranged.status_code == 206
    assert ranged.content == b"2345"
    assert ranged.headers["content-range"] == "bytes 2-5/10"


@pytest.mark.parametrize("name", ["..", "../outside.txt", "/etc/passwd", "sub/file"])
def test_folder_file_rejects_unsafe_name(monkeypatch, tmp_path, name):
    root = tmp_path / "music"
    root.mkdir()
    (root / "inside.txt").write_text("ok", encoding="utf-8")

    app = create_app()
    with TestClient(app) as client:
        original = app.state.library.settings()
        try:
            app.state.library.save_settings({"save_dir": str(root)})
            response = client.get("/api/folder/file", params={"name": name})
        finally:
            app.state.library.save_settings({"save_dir": original["save_dir"]})

    assert 400 <= response.status_code < 500


def test_folder_file_rejects_symlink_escape(monkeypatch, tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = root / "escape.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        # Windows 默认没有创建符号链接的权限；用 Path.resolve 的返回模拟逃逸。
        link.write_text("inside", encoding="utf-8")
        real_resolve = Path.resolve

        def fake_resolve(self, strict=False):
            if self == link:
                return real_resolve(outside, strict=strict)
            return real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", fake_resolve)

    app = create_app()
    with TestClient(app) as client:
        original = app.state.library.settings()
        try:
            app.state.library.save_settings({"save_dir": str(root)})
            response = client.get("/api/folder/file", params={"name": "escape.txt"})
        finally:
            app.state.library.save_settings({"save_dir": original["save_dir"]})

    assert response.status_code == 403
