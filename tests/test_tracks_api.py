"""MoviePilot 只读预检与整曲流接口测试（本地假上游，不碰真实曲库）。"""

from __future__ import annotations

import io
import re
import threading
import time
import wave
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import musicdock.api as api_module
from musicdock import config
from musicdock.api import create_app
from musicdock.models import Track
from musicdock.sources import kuwo as kuwo_module


def _make_wav(seconds: float = 2.0, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(seconds * rate))
    return buffer.getvalue()


WAV_AUDIO = _make_wav()
MP3_AUDIO = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64" * 64
FLAC_AUDIO = b"fLaC\x00\x00\x00\x22" + b"fake-flac-body-" * 16
HTML_BODY = b"<html><body>upstream error page</body></html>"


@dataclass
class FakeUpstream:
    base_url: str
    requests: list[dict[str, str]] = field(default_factory=list)
    mode: str = "flac"
    server: ThreadingHTTPServer | None = None
    thread: threading.Thread | None = None


@pytest.fixture
def upstream():
    state = FakeUpstream(base_url="")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send(self, status: int, body: bytes, content_type: str, extra=None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(self, payload: dict) -> None:
            import json

            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json")

        def _serve_audio(self, body: bytes, content_type: str) -> None:
            range_header = self.headers.get("Range", "")
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            if match:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else len(body) - 1
                end = min(end, len(body) - 1)
                if start >= len(body):
                    self._send(
                        416,
                        b"",
                        "audio/mpeg",
                        {"Content-Range": f"bytes */{len(body)}"},
                    )
                    return
                chunk = body[start : end + 1]
                self._send(
                    206,
                    chunk,
                    content_type,
                    {
                        "Accept-Ranges": "bytes",
                        "Content-Range": f"bytes {start}-{end}/{len(body)}",
                    },
                )
                return
            self._send(200, body, content_type, {"Accept-Ranges": "bytes"})

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            state.requests.append(
                {
                    "path": parsed.path,
                    "query": parsed.query,
                    "range": self.headers.get("Range", ""),
                }
            )
            if parsed.path == "/kuwo":
                rid = (query.get("rid") or [""])[0]
                br = (query.get("br") or [""])[0]
                if rid == "fail":
                    self._send_json({"data": {}})
                    return
                if rid == "html":
                    self._send_json(
                        {
                            "data": {
                                "url": state.base_url + "/html",
                                "format": "wav",
                                "bitrate": "0",
                            }
                        }
                    )
                    return
                if rid == "missing":
                    self._send_json(
                        {
                            "data": {
                                "url": state.base_url + "/missing",
                                "format": "mp3",
                                "bitrate": "320",
                            }
                        }
                    )
                    return
                available = {
                    "flac": {"2000kflac", "320kmp3", "128kmp3"},
                    "320kmp3": {"320kmp3", "128kmp3"},
                    "128kmp3": {"128kmp3"},
                }
                if br not in available.get(state.mode, set()):
                    self._send_json({"data": {}})
                    return
                if br == "2000kflac":
                    self._send_json(
                        {
                            "data": {
                                "url": state.base_url + "/audio.wav",
                                "format": "wav",
                                "bitrate": "0",
                            }
                        }
                    )
                else:
                    bitrate = "320" if br == "320kmp3" else "128"
                    self._send_json(
                        {
                            "data": {
                                "url": state.base_url + "/audio.mp3",
                                "format": "mp3",
                                "bitrate": bitrate,
                            }
                        }
                    )
                return
            if parsed.path == "/audio.wav":
                self._serve_audio(WAV_AUDIO, "audio/wav")
                return
            if parsed.path == "/audio.mp3":
                self._serve_audio(MP3_AUDIO, "audio/mpeg")
                return
            if parsed.path == "/audio.flac":
                self._serve_audio(FLAC_AUDIO, "audio/flac")
                return
            if parsed.path == "/html":
                self._send(200, HTML_BODY, "text/html; charset=utf-8")
                return
            if parsed.path == "/missing":
                self._send(404, b"not found", "text/plain")
                return
            self._send(404, b"not found", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.server = server
    state.base_url = f"http://127.0.0.1:{server.server_port}"
    state.thread = threading.Thread(target=server.serve_forever, daemon=True)
    state.thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        if state.thread:
            state.thread.join(timeout=3)


@pytest.fixture
def kuwo_upstream(monkeypatch: pytest.MonkeyPatch, upstream: FakeUpstream):
    monkeypatch.setattr(kuwo_module, "_URL", upstream.base_url + "/kuwo")
    return upstream


def _kuwo_track(source_id: str = "ok") -> Track:
    return Track(
        source="kuwo",
        source_id=source_id,
        title="只读接口测试曲",
        artists=["测试歌手"],
        album="测试专辑",
        duration=120,
        qualities=["flac", "320k", "128k"],
    )


def _tree(root: Path) -> list[tuple[str, int]]:
    if not root.exists():
        return []
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size)
        for path in root.rglob("*")
        if path.is_file()
    )


def _kuwo_brs(requests: list[dict[str, str]], rid: str) -> list[str]:
    result: list[str] = []
    for item in requests:
        if item["path"] != "/kuwo":
            continue
        query = parse_qs(item["query"])
        if (query.get("rid") or [""])[0] == rid:
            result.append((query.get("br") or [""])[0])
    return result


def test_tracks_endpoints_require_login(kuwo_upstream: FakeUpstream):
    app = create_app()
    with TestClient(app) as client:
        track = _kuwo_track()
        app.state.search.remember([track])
        client.cookies.clear()

        checked = client.post(
            "/api/tracks/check",
            json={"uids": [track.uid], "quality": "lossless"},
        )
        downloaded = client.get(
            "/api/tracks/download",
            params={"uid": track.uid, "quality": "lossless"},
        )
        assert checked.status_code == 401
        assert checked.headers["content-type"].startswith("application/json")
        assert checked.json()["detail"] == "请先登录"
        assert downloaded.status_code == 401
        assert downloaded.headers["content-type"].startswith("application/json")
        assert downloaded.json()["detail"] == "请先登录"
        assert kuwo_upstream.requests == []


def test_check_expired_uid_is_per_item_and_download_is_404(kuwo_upstream: FakeUpstream):
    app = create_app()
    with TestClient(app) as client:
        track = _kuwo_track("expired")
        app.state.search.remember([track])
        app.state.search._tracks[track.uid] = (
            time.time() - app.state.search._ttl - 1,
            track,
        )

        response = client.post(
            "/api/tracks/check",
            json={"uids": [track.uid], "quality": "lossless"},
        )
        assert response.status_code == 200
        result = response.json()["results"][0]
        assert result["uid"] == track.uid
        assert result["available"] is False
        assert "重新搜索" in result["reason"]
        assert track.uid not in app.state.search._tracks

        download = client.get(
            "/api/tracks/download",
            params={"uid": track.uid, "quality": "lossless"},
        )
        assert download.status_code == 404
        assert download.headers["content-type"].startswith("application/json")
        assert "重新搜索" in download.json()["detail"]


def test_check_and_download_stream_leave_library_and_music_untouched(
    kuwo_upstream: FakeUpstream, monkeypatch: pytest.MonkeyPatch
):
    app = create_app()
    with TestClient(app) as client:
        track = _kuwo_track()
        app.state.search.remember([track])
        created = app.state.search._tracks[track.uid][0]
        before_stats = app.state.library.stats()
        before_rows = app.state.library.list(limit=1000)
        before_music = _tree(config.MUSIC_DIR)
        before_cache = _tree(config.CACHE_DIR)
        before_snapshot = app.state.manager.snapshot()
        before_jobs = dict(app.state.manager.jobs)
        preview_calls: list[str] = []
        original_require = api_module._require_track

        def spy_require(request, uid):
            preview_calls.append(uid)
            return original_require(request, uid)

        monkeypatch.setattr(api_module, "_require_track", spy_require)

        checked = client.post(
            "/api/tracks/check",
            json={"uids": [track.uid, "missing:0"], "quality": "lossless"},
        )
        assert checked.status_code == 200
        results = checked.json()["results"]
        assert [item["uid"] for item in results] == [track.uid, "missing:0"]
        success = results[0]
        assert success == {
            "uid": track.uid,
            "available": True,
            "quality": "flac",
            "ext": "wav",
            "size": len(WAV_AUDIO),
            "bitrate": 0,
            "reason": "",
        }
        assert results[1]["available"] is False
        assert results[1]["reason"]
        assert kuwo_upstream.base_url not in checked.text

        downloaded = client.get(
            "/api/tracks/download",
            params={"uid": track.uid, "quality": "lossless"},
        )
        assert downloaded.status_code == 200
        assert downloaded.headers["content-type"].startswith("audio/wav")
        assert int(downloaded.headers["content-length"]) == len(WAV_AUDIO)
        assert downloaded.content == WAV_AUDIO
        assert "location" not in downloaded.headers
        assert kuwo_upstream.base_url.encode() not in downloaded.content
        with wave.open(io.BytesIO(downloaded.content), "rb") as handle:
            duration = handle.getnframes() / handle.getframerate()
        assert duration == pytest.approx(2.0)

        # 预检/下载不刷新搜索缓存时间戳，也不触碰曲库、下载队列和目录文件。
        assert app.state.search._tracks[track.uid][0] == created
        assert app.state.library.stats() == before_stats
        assert app.state.library.list(limit=1000) == before_rows
        assert _tree(config.MUSIC_DIR) == before_music
        assert _tree(config.CACHE_DIR) == before_cache
        assert app.state.manager.snapshot() == before_snapshot
        assert app.state.manager.jobs == before_jobs
        assert app.state.manager.queue.qsize() == 0
        assert preview_calls == []


def test_lossless_downgrade_and_quality_preference(kuwo_upstream: FakeUpstream):
    app = create_app()
    with TestClient(app) as client:
        kuwo_upstream.mode = "320kmp3"
        track = _kuwo_track("down320")
        app.state.search.remember([track])
        checked = client.post(
            "/api/tracks/check",
            json={"uids": [track.uid], "quality": "lossless"},
        )
        result = checked.json()["results"][0]
        assert result["available"] is True
        assert result["quality"] == "320k"
        assert result["ext"] == "mp3"
        assert result["bitrate"] == 320
        assert result["size"] == len(MP3_AUDIO)
        assert _kuwo_brs(kuwo_upstream.requests, "down320") == [
            "2000kflac",
            "320kmp3",
        ]
        downgraded_stream = client.get(
            "/api/tracks/download",
            params={"uid": track.uid, "quality": "lossless"},
        )
        assert downgraded_stream.status_code == 200
        assert downgraded_stream.headers["content-type"].startswith("audio/mpeg")
        assert int(downgraded_stream.headers["content-length"]) == len(MP3_AUDIO)
        assert downgraded_stream.content == MP3_AUDIO

        kuwo_upstream.mode = "128kmp3"
        track128 = _kuwo_track("down128")
        app.state.search.remember([track128])
        checked = client.post(
            "/api/tracks/check",
            json={"uids": [track128.uid], "quality": "lossless"},
        )
        result = checked.json()["results"][0]
        assert result["available"] is True
        assert result["quality"] == "128k"
        assert result["bitrate"] == 128
        assert _kuwo_brs(kuwo_upstream.requests, "down128") == [
            "2000kflac",
            "320kmp3",
            "128kmp3",
        ]

        kuwo_upstream.mode = "flac"
        standard = _kuwo_track("standard")
        app.state.search.remember([standard])
        checked = client.post(
            "/api/tracks/check",
            json={"uids": [standard.uid], "quality": "standard"},
        )
        result = checked.json()["results"][0]
        assert result["available"] is True
        assert result["quality"] == "320k"
        assert _kuwo_brs(kuwo_upstream.requests, "standard") == ["320kmp3"]
        standard_stream = client.get(
            "/api/tracks/download",
            params={"uid": standard.uid, "quality": "standard"},
        )
        assert standard_stream.status_code == 200
        assert standard_stream.headers["content-type"].startswith("audio/mpeg")
        assert standard_stream.content == MP3_AUDIO
        assert "2000kflac" not in _kuwo_brs(kuwo_upstream.requests, "standard")

        best = _kuwo_track("best")
        app.state.search.remember([best])
        checked = client.post(
            "/api/tracks/check",
            json={"uids": [best.uid], "quality": "best"},
        )
        assert checked.json()["results"][0]["quality"] == "flac"
        assert _kuwo_brs(kuwo_upstream.requests, "best")[0] == "2000kflac"


def test_batch_isolates_resolution_and_audio_failures(kuwo_upstream: FakeUpstream):
    app = create_app()
    with TestClient(app) as client:
        ok = _kuwo_track("ok")
        fail = _kuwo_track("fail")
        html = _kuwo_track("html")
        missing = _kuwo_track("missing")
        app.state.search.remember([ok, fail, html, missing])
        response = client.post(
            "/api/tracks/check",
            json={
                "uids": [ok.uid, fail.uid, html.uid, missing.uid, "gone:0"],
                "quality": "lossless",
            },
        )
        assert response.status_code == 200
        results = response.json()["results"]
        assert [item["available"] for item in results] == [True, False, False, False, False]
        assert results[0]["quality"] == "flac"
        for item in results[1:]:
            assert item["quality"] == ""
            assert item["ext"] == ""
            assert item["size"] == 0
            assert item["bitrate"] == 0
            assert item["reason"]
            assert "http://" not in item["reason"]
            assert "https://" not in item["reason"]

        unavailable = client.get(
            "/api/tracks/download",
            params={"uid": fail.uid, "quality": "lossless"},
        )
        assert unavailable.status_code == 409
        assert unavailable.headers["content-type"].startswith("application/json")
        assert unavailable.json()["detail"]
        assert kuwo_upstream.base_url not in unavailable.text

        bad_audio = client.get(
            "/api/tracks/download",
            params={"uid": html.uid, "quality": "lossless"},
        )
        assert bad_audio.status_code == 409
        assert bad_audio.headers["content-type"].startswith("application/json")
        assert "音频" in bad_audio.json()["detail"]
        assert "<html" not in bad_audio.text.lower()
        assert kuwo_upstream.base_url not in bad_audio.text

        missing_audio = client.get(
            "/api/tracks/download",
            params={"uid": missing.uid, "quality": "lossless"},
        )
        assert missing_audio.status_code == 409
        assert missing_audio.headers["content-type"].startswith("application/json")
        assert "HTTP 404" in missing_audio.json()["detail"]


def test_check_batch_limits_and_quality_validation(kuwo_upstream: FakeUpstream):
    app = create_app()
    with TestClient(app) as client:
        empty = client.post("/api/tracks/check", json={"uids": []})
        assert empty.status_code == 400
        assert "uids" in empty.json()["detail"]

        too_many = client.post(
            "/api/tracks/check", json={"uids": [f"x:{index}" for index in range(51)]}
        )
        assert too_many.status_code == 400
        assert "50" in too_many.json()["detail"]

        invalid = client.post(
            "/api/tracks/check", json={"uids": ["x:1"], "quality": "ultra"}
        )
        assert invalid.status_code == 400
        assert "quality" in invalid.json()["detail"]

        invalid_download = client.get(
            "/api/tracks/download", params={"uid": "x:1", "quality": "ultra"}
        )
        assert invalid_download.status_code == 400
        assert invalid_download.headers["content-type"].startswith("application/json")
        assert "quality" in invalid_download.json()["detail"]
