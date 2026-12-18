"""MoviePilot 只读曲目接口的公共逻辑：解析、探测和整曲流转发。

这里只使用音源现有的 ``resolve`` 路径读取音频，不经过下载队列，也不调用
曲库、封面或歌词的落盘逻辑。
"""

from __future__ import annotations

import asyncio
import copy
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from .http import sniff_ext
from .models import AudioTarget, Track
from .sources import get_source

QUALITY_VALUES = ("lossless", "best", "standard")
SEARCH_EXPIRED_REASON = "搜索结果已过期，请重新搜索"

_RESOLVE_TIMEOUT = 35.0
_PROBE_BYTES = 4096
_HEAD_BYTES = 64
_AUDIO_TYPES = {
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
    "aiff": "audio/aiff",
    "aif": "audio/aiff",
    "wma": "audio/x-ms-wma",
    "ape": "audio/ape",
    "alac": "audio/mp4",
}
_URL_RE = re.compile(r"https?://[^\s\"'<>，。；;]+")
_CHINESE_RE = re.compile(r"[\u3400-\u9fff]")


class TrackUnavailable(RuntimeError):
    """曲目无法提供可读的整曲流。"""


@dataclass(slots=True)
class ProbeResult:
    available: bool
    size: int = 0
    reason: str = ""


def error_reason(exc: BaseException) -> str:
    """把解析/探测异常转成可公开展示的中文原因，去掉可能的直链。"""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return "解析音频超时，请稍后重试"
    text = _URL_RE.sub("上游地址", str(exc) or "")
    text = " ".join(text.split())
    if not text:
        return "这首暂时无法下载，请稍后重试"
    if not _CHINESE_RE.search(text):
        text = f"暂时无法下载：{text}"
    return text[:300]


def _int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _clean_ext(value: Any) -> str:
    return str(value or "").strip().lower().lstrip(".")


def _looks_like_error_payload(content_type: str, head: bytes) -> bool:
    """优先按音频魔数判断，避免把标错 Content-Type 的音频误判成网页。"""
    if sniff_ext(head):
        return False
    kind = (content_type or "").lower().split(";", 1)[0].strip()
    if kind.startswith(
        ("text/html", "application/json", "text/plain", "application/xml", "text/xml")
    ):
        return True
    return head.lstrip().startswith((b"<", b"{", b"["))


def _is_audio_head(content_type: str, head: bytes) -> bool:
    if not head:
        return False
    if sniff_ext(head):
        return True
    kind = (content_type or "").lower().split(";", 1)[0].strip()
    return kind.startswith("audio/") and not _looks_like_error_payload(content_type, head)


def _content_total(response: httpx.Response, target: AudioTarget) -> int:
    content_range = response.headers.get("content-range", "")
    match = re.search(r"/(\d+)\s*$", content_range)
    if match:
        return int(match.group(1))
    if response.status_code == 200 and response.headers.get("content-length"):
        length = _int(response.headers.get("content-length"))
        if length > 0:
            return length
    return max(0, _int(target.size))


def _content_length(response: httpx.Response, target: AudioTarget) -> int:
    encoding = (response.headers.get("content-encoding") or "").lower()
    if not encoding or encoding == "identity":
        length = _int(response.headers.get("content-length"))
        if length > 0:
            return length
        return max(0, _int(target.size))
    return 0


def _media_type(target: AudioTarget, head: bytes) -> str:
    ext = _clean_ext(target.ext)
    detected = sniff_ext(head)
    # 与下载路径的容器修正保持一致：声明的 mp3 实际是别的格式时按真实格式返回。
    if (not ext or ext == "mp3") and detected:
        ext = detected
    return _AUDIO_TYPES.get(ext, "application/octet-stream")


async def resolve_target(
    client: httpx.AsyncClient, track: Track, quality: str
) -> AudioTarget:
    """沿用正式下载的解析入口和音质参数。

    传入 Track 的副本，避免个别音源在 resolve 中顺手补封面字段时改动搜索缓存。
    """
    source = get_source(track.source)
    prefer_lossless = quality != "standard"
    return await asyncio.wait_for(
        source.resolve(client, copy.deepcopy(track), prefer_lossless=prefer_lossless),
        timeout=_RESOLVE_TIMEOUT,
    )


async def probe_target(client: httpx.AsyncClient, target: AudioTarget) -> ProbeResult:
    """用一次小范围 GET 确认音频头可读，不落盘也不读完整个文件。"""
    headers = {**(target.headers or {}), "Accept": "*/*"}
    response: httpx.Response | None = None
    try:
        for with_range in (True, False):
            request_headers = dict(headers)
            if with_range:
                request_headers["Range"] = f"bytes=0-{_PROBE_BYTES - 1}"
            request = client.build_request(
                "GET",
                target.url,
                headers=request_headers,
                timeout=httpx.Timeout(20.0, connect=10.0, read=20.0),
            )
            response = await client.send(request, stream=True, follow_redirects=True)
            # 个别源不接受 Range；去掉 Range 再取开头，仍然只读少量字节。
            if with_range and response.status_code == 416:
                await response.aclose()
                response = None
                continue
            break
        assert response is not None
        if response.status_code not in (200, 206):
            return ProbeResult(False, reason=f"音频源返回 HTTP {response.status_code}")
        chunks: list[bytes] = []
        received = 0
        async for chunk in response.aiter_bytes():
            if not chunk:
                continue
            chunks.append(chunk)
            received += len(chunk)
            if received >= _HEAD_BYTES:
                break
        head = b"".join(chunks)[:_HEAD_BYTES]
        if not head:
            return ProbeResult(False, reason="音频源返回了空内容")
        content_type = response.headers.get("content-type", "")
        if not _is_audio_head(content_type, head):
            return ProbeResult(False, reason="音频源返回的不是可读音频，可能已失效")
        return ProbeResult(True, size=_content_total(response, target))
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException):
        return ProbeResult(False, reason="读取音频超时，请稍后重试")
    except Exception as exc:
        return ProbeResult(False, reason=error_reason(exc))
    finally:
        if response is not None:
            await response.aclose()


def _failed(uid: str, reason: str) -> dict[str, Any]:
    return {
        "uid": uid,
        "available": False,
        "quality": "",
        "ext": "",
        "size": 0,
        "bitrate": 0,
        "reason": reason,
    }


async def check_tracks(
    client: httpx.AsyncClient,
    entries: list[tuple[str, Track | None]],
    quality: str,
) -> list[dict[str, Any]]:
    """逐首检查；任何一首失败都只落在该首结果里。"""
    semaphore = asyncio.Semaphore(4)

    async def check_one(uid: str, track: Track | None) -> dict[str, Any]:
        if track is None:
            return _failed(uid, SEARCH_EXPIRED_REASON)
        async with semaphore:
            try:
                target = await resolve_target(client, track, quality)
                probe = await probe_target(client, target)
                if not probe.available:
                    return _failed(uid, probe.reason or "音频不可读")
                return {
                    "uid": uid,
                    "available": True,
                    "quality": str(target.quality or ""),
                    "ext": _clean_ext(target.ext),
                    "size": max(0, _int(target.size)) or max(0, probe.size),
                    "bitrate": max(0, _int(target.bitrate)),
                    "reason": "",
                }
            except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException):
                return _failed(uid, "解析音频超时，请稍后重试")
            except Exception as exc:
                return _failed(uid, error_reason(exc))

    return list(await asyncio.gather(*(check_one(uid, track) for uid, track in entries)))


@dataclass(slots=True)
class PreparedAudioStream:
    response: httpx.Response
    client: httpx.AsyncClient
    iterator: AsyncIterator[bytes]
    initial: list[bytes]
    headers: dict[str, str]
    media_type: str

    async def aclose(self) -> None:
        try:
            await self.response.aclose()
        finally:
            await self.client.aclose()

    async def iter_bytes(self) -> AsyncIterator[bytes]:
        try:
            for chunk in self.initial:
                if chunk:
                    yield chunk
            async for chunk in self.iterator:
                if chunk:
                    yield chunk
        finally:
            await self.aclose()


async def open_audio_stream(
    client: httpx.AsyncClient, target: AudioTarget
) -> PreparedAudioStream:
    """打开上游整曲流，先预读音频头；确认是音频后才交给 StreamingResponse。"""
    response: httpx.Response | None = None
    try:
        request = client.build_request(
            "GET",
            target.url,
            headers={**(target.headers or {}), "Accept": "*/*"},
            timeout=httpx.Timeout(60.0, connect=15.0, read=60.0),
        )
        response = await client.send(request, stream=True, follow_redirects=True)
        if response.status_code not in (200, 206):
            raise TrackUnavailable(f"音频源返回 HTTP {response.status_code}")
        iterator = response.aiter_bytes()
        initial: list[bytes] = []
        received = 0
        while received < _HEAD_BYTES:
            try:
                chunk = await iterator.__anext__()
            except StopAsyncIteration:
                break
            if not chunk:
                continue
            initial.append(chunk)
            received += len(chunk)
        head = b"".join(initial)[:_HEAD_BYTES]
        if not head:
            raise TrackUnavailable("音频源返回了空内容")
        content_type = response.headers.get("content-type", "")
        if not _is_audio_head(content_type, head):
            raise TrackUnavailable("音频源返回的不是可读音频，可能已失效")
        headers: dict[str, str] = {"Cache-Control": "no-store"}
        length = _content_length(response, target)
        if length:
            headers["Content-Length"] = str(length)
        return PreparedAudioStream(
            response=response,
            client=client,
            iterator=iterator,
            initial=initial,
            headers=headers,
            media_type=_media_type(target, head),
        )
    except Exception:
        if response is not None:
            await response.aclose()
        raise
