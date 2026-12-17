"""酷我试听的加密格式识别与降级回归测试（不联网）。"""

import httpx
import pytest

from musicdock.models import AudioTarget, Track
from musicdock.sources import kuwo
from musicdock.sources.base import SourceError


def _track() -> Track:
    return Track(
        source="kuwo",
        source_id="152809941",
        title="志明与春娇",
        artists=["周杰伦"],
        qualities=["320k", "128k"],
    )


@pytest.mark.parametrize("fmt", ["mgg", "mflac"])
async def test_kuwo_rejects_encrypted_formats(monkeypatch, fmt):
    async def fake_fetch(*args, **kwargs):
        return httpx.Response(
            200,
            json={
                "data": {
                    "url": f"https://cdn.example/song.{fmt}",
                    "format": fmt,
                    "bitrate": 22000,
                }
            },
        )

    monkeypatch.setattr(kuwo, "fetch", fake_fetch)
    source = kuwo.KuwoSource()

    assert await source._convert(object(), "152809941", "320kmp3") is None


async def test_kuwo_preview_falls_back_to_public_mp3(monkeypatch):
    calls: list[str] = []
    source = kuwo.KuwoSource()

    async def fake_convert(client, song_id, br):
        calls.append(br)
        if br == "320kmp3":
            return None
        return AudioTarget(
            url="https://cdn.example/song-128.mp3",
            ext="mp3",
            bitrate=128,
            quality="128k",
            provider="酷我 · 移动端公开接口",
        )

    monkeypatch.setattr(source, "_convert", fake_convert)
    target = await source.resolve(object(), _track(), prefer_lossless=False)

    assert calls == ["320kmp3", "128kmp3"]
    assert target.quality == "128k"
    assert target.ext == "mp3"


async def test_kuwo_lossless_download_falls_back_to_128k(monkeypatch):
    calls: list[str] = []
    source = kuwo.KuwoSource()

    async def fake_convert(client, song_id, br):
        calls.append(br)
        if br == "128kmp3":
            return AudioTarget(
                url="https://cdn.example/song-128.mp3",
                ext="mp3",
                bitrate=128,
                quality="128k",
                provider="酷我 · 移动端公开接口",
            )
        return None

    monkeypatch.setattr(source, "_convert", fake_convert)
    target = await source.resolve(object(), _track(), prefer_lossless=True)

    assert calls == ["2000kflac", "320kmp3", "128kmp3"]
    assert target.quality == "128k"


async def test_kuwo_reports_no_playable_address(monkeypatch):
    source = kuwo.KuwoSource()

    async def fake_convert(client, song_id, br):
        return None

    monkeypatch.setattr(source, "_convert", fake_convert)
    with pytest.raises(SourceError):
        await source.resolve(object(), _track(), prefer_lossless=False)
