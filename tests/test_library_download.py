"""曲库歌曲下载附件接口测试（与封面下载区分开）。"""

import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from musicdock.api import create_app


def _add_audio(app, path: Path) -> dict:
    return app.state.library.add(
        uid=f"test:{uuid.uuid4().hex}",
        source="netease",
        source_id="259138",
        title="青花瓷",
        artists=["刘芳"],
        album="",
        quality="flac",
        ext="flac",
        path=path,
        size=path.stat().st_size,
        duration=3,
        cover_url="",
        provider="单元测试",
        lyrics=False,
    )


def test_library_download_returns_audio_attachment(tmp_path: Path):
    app = create_app()
    audio = tmp_path / "刘芳 - 青花瓷.flac"
    audio.write_bytes(b"fLaC" + b"\x00" * 996)
    with TestClient(app) as client:
        item = _add_audio(app, audio)
        try:
            full = client.get(f"/api/library/{item['id']}/download")
            ranged = client.get(
                f"/api/library/{item['id']}/download",
                headers={"Range": "bytes=0-3"},
            )
        finally:
            app.state.library.delete(item["id"])

    assert full.status_code == 200
    assert full.content == audio.read_bytes()
    assert full.headers["content-type"] == "audio/flac"
    disposition = full.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert quote("刘芳 - 青花瓷.flac") in disposition

    assert ranged.status_code == 206
    assert ranged.content == b"fLaC"
    assert ranged.headers["content-range"] == "bytes 0-3/1000"
    assert ranged.headers["content-disposition"] == disposition


def test_library_download_missing_file_is_404(tmp_path: Path):
    app = create_app()
    audio = tmp_path / "missing.flac"
    audio.write_bytes(b"fLaC")
    with TestClient(app) as client:
        item = _add_audio(app, audio)
        audio.unlink()
        try:
            response = client.get(f"/api/library/{item['id']}/download")
            missing = client.get("/api/library/999999/download")
        finally:
            app.state.library.delete(item["id"])

    assert response.status_code == 404
    assert missing.status_code == 404
