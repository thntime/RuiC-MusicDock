"""网易云试听回退与代理响应头的回归测试（不联网）。"""

import httpx
from fastapi.testclient import TestClient

from musicdock import api as api_module
from musicdock.api import create_app
from musicdock.models import AudioTarget, Track
from musicdock.sources import netease


def _track() -> Track:
    return Track(
        source="netease",
        source_id="386538",
        title="温柔",
        artists=["五月天"],
        qualities=["flac", "320k", "128k"],
    )


async def test_preview_keeps_official_audio_when_available(monkeypatch):
    events: list[str] = []
    seen_headers: dict[str, str] = {}

    async def fake_fetch_json(*args, **kwargs):
        events.append("official")
        seen_headers.update(kwargs.get("headers") or {})
        return {
            "data": [
                {
                    "url": "https://official.example/song.mp3",
                    "br": 320000,
                    "size": 1234,
                }
            ]
        }

    async def unexpected_mirror(*args, **kwargs):
        events.append("mirror")
        raise AssertionError("官方播放地址可用时，试听不应先走无损镜像")

    monkeypatch.setattr(netease, "fetch_json", fake_fetch_json)
    monkeypatch.setattr(netease, "mirror_available", lambda: True)
    monkeypatch.setattr(netease, "resolve_netease_lossless", unexpected_mirror)

    target = await netease.NeteaseSource().resolve(
        object(), _track(), prefer_lossless=False
    )

    assert target.url == "https://official.example/song.mp3"
    assert target.provider == "网易云 · 官方播放地址"
    assert events == ["official"]
    assert "os=pc" in seen_headers.get("Cookie", "")


async def test_lossless_download_official_request_does_not_use_trial_cookie(monkeypatch):
    seen_headers: dict[str, str] = {}

    async def fake_fetch_json(*args, **kwargs):
        seen_headers.update(kwargs.get("headers") or {})
        return {
            "data": [
                {
                    "url": "https://official.example/full.mp3",
                    "br": 320000,
                    "size": 1234,
                }
            ]
        }

    monkeypatch.setattr(netease, "mirror_available", lambda: False)
    monkeypatch.setattr(netease, "fetch_json", fake_fetch_json)

    target = await netease.NeteaseSource().resolve(
        object(), _track(), prefer_lossless=True
    )

    assert target.url == "https://official.example/full.mp3"
    assert "Cookie" not in seen_headers


async def test_preview_falls_back_to_public_mirror(monkeypatch):
    events: list[str] = []

    async def fake_fetch_json(*args, **kwargs):
        events.append("official")
        return {"data": [{"url": None, "br": 0, "fee": 1}]}

    async def fake_probe_audio(*args, **kwargs):
        events.append("outer")
        return {"ok": False, "content_type": "text/html"}

    async def fake_mirror(*args, **kwargs):
        events.append("mirror")
        return AudioTarget(
            url="https://mirror.example/song.flac",
            ext="flac",
            bitrate=999,
            quality="flac",
            size=1234,
            provider="GD 音乐台 · 公开镜像",
        )

    monkeypatch.setattr(netease, "fetch_json", fake_fetch_json)
    monkeypatch.setattr(netease, "probe_audio", fake_probe_audio)
    monkeypatch.setattr(netease, "mirror_available", lambda: True)
    monkeypatch.setattr(netease, "resolve_netease_lossless", fake_mirror)

    target = await netease.NeteaseSource().resolve(
        object(), _track(), prefer_lossless=False
    )

    assert target.url == "https://mirror.example/song.flac"
    assert target.quality == "flac"
    assert events == ["official", "outer", "mirror"]


async def test_lossless_download_still_prefers_mirror(monkeypatch):
    events: list[str] = []

    async def fake_mirror(*args, **kwargs):
        events.append("mirror")
        return AudioTarget(
            url="https://mirror.example/song.flac",
            ext="flac",
            bitrate=999,
            quality="flac",
            provider="GD 音乐台 · 公开镜像",
        )

    async def unexpected_official(*args, **kwargs):
        events.append("official")
        raise AssertionError("无损下载已有镜像时，不应再请求官方播放地址")

    monkeypatch.setattr(netease, "mirror_available", lambda: True)
    monkeypatch.setattr(netease, "resolve_netease_lossless", fake_mirror)
    monkeypatch.setattr(netease, "fetch_json", unexpected_official)

    target = await netease.NeteaseSource().resolve(
        object(), _track(), prefer_lossless=True
    )

    assert target.quality == "flac"
    assert events == ["mirror"]


async def test_preview_uses_resolved_audio_content_type(monkeypatch):
    seen: dict[str, object] = {}

    class FakeSource:
        async def resolve(self, client, track, prefer_lossless=True):
            seen["prefer_lossless"] = prefer_lossless
            return AudioTarget(
                url="https://mirror.example/song.flac",
                ext="flac",
                bitrate=999,
                quality="flac",
                provider="GD 音乐台 · 公开镜像",
            )

    def handler(request: httpx.Request) -> httpx.Response:
        seen["range"] = request.headers.get("range")
        return httpx.Response(
            206,
            headers={
                "content-type": "audio/mpeg",
                "content-length": "4",
                "content-range": "bytes 0-3/4",
            },
            stream=httpx.ByteStream(b"fLaC"),
            request=request,
        )

    def fake_make_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    app = create_app()
    with TestClient(app) as client:
        app.state.search.remember([_track()])
        monkeypatch.setattr(api_module, "get_source", lambda key: FakeSource())
        monkeypatch.setattr(api_module, "make_client", fake_make_client)
        response = client.get(
            "/api/preview/netease:386538", headers={"Range": "bytes=0-3"}
        )

    assert response.status_code == 206
    assert response.content == b"fLaC"
    assert response.headers["content-type"] == "audio/flac"
    assert response.headers["accept-ranges"] == "bytes"
    assert seen["prefer_lossless"] is False
    assert seen["range"] == "bytes=0-3"
