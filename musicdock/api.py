"""FastAPI 应用：搜索、歌词、下载队列、曲库与设置。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .auth import (
    AuthStore,
    COOKIE_NAME,
    DuplicateUsername,
    SESSION_TTL,
    UserNotFound,
    bootstrap_admin,
    cookie_secure,
    public_user,
)
from .config import APP_CN, APP_NAME, MUSIC_DIR, ensure_dirs
from .cover import cover_extension, cover_mime, fetch_image
from .download import DownloadManager
from .http import make_client
from .library import Library
from .lyrics import LyricsService
from .models import Track
from .platform_utils import folder_mode, open_folder, remove_file, reveal_path
from .playlist import fetch_playlist
from .search import SearchService
from .tagging import read_cover, read_lyrics
from .textutils import sanitize_filename
import httpx

from .sources import BY_KEY, get_source, source_infos
from .sources import mirrors
from .sources.base import SourceError
from .track_service import (
    QUALITY_VALUES,
    SEARCH_EXPIRED_REASON,
    TrackUnavailable,
    check_tracks,
    error_reason,
    open_audio_stream,
    resolve_target,
)

def _resolve_web_dir() -> Path:
    """PyInstaller 打包后静态文件在 _MEIPASS/web，源码运行时在项目根目录。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        bundled = Path(base) / "web"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent.parent / "web"


WEB_DIR = _resolve_web_dir()
_AUDIO_TYPES = {
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
    "aiff": "audio/aiff",
}
_PUBLIC_API_PATHS = frozenset(
    {"/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/status"}
)
_LOGIN_STATIC_PATHS = frozenset(
    {
        "/static/login.html",
        "/static/login.css",
        "/static/login.js",
        "/static/styles.css",
        "/static/favicon.svg",
    }
)
_DISABLED_DOC_PATHS = frozenset({"/docs", "/redoc", "/openapi.json"})


def _login_page_response() -> Response:
    target = WEB_DIR / "login.html"
    if not target.exists():
        return JSONResponse({"detail": "登录页文件缺失"}, status_code=500)
    return FileResponse(target, headers={"Cache-Control": "no-store"})


class DownloadRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    quality: str = "lossless"


class TracksCheckRequest(BaseModel):
    uids: list[str] = Field(default_factory=list)
    quality: str = "lossless"


class PlaylistRequest(BaseModel):
    url: str


class SettingsUpdate(BaseModel):
    save_dir: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=4)
    mirror_enabled: bool | None = None
    quality_pref: str | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str
    nickname: str
    password: str


class UserUpdateRequest(BaseModel):
    nickname: str | None = None
    password: str | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    library = Library()
    auth_store = AuthStore(library.path)
    bootstrap_message = bootstrap_admin(auth_store)
    settings = library.settings()
    mirrors.set_enabled(settings.get("mirror_enabled", "1") == "1")
    search = SearchService()
    lyrics = LyricsService()
    manager = DownloadManager(
        library=library,
        search=search,
        lyrics=lyrics,
        concurrency=int(settings.get("concurrency", "2") or 2),
    )
    await manager.start()
    app.state.library = library
    app.state.auth_store = auth_store
    app.state.auth_bootstrap_message = bootstrap_message
    app.state.search = search
    app.state.lyrics = lyrics
    app.state.manager = manager
    app.state.started_at = time.time()
    try:
        yield
    finally:
        await manager.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="MusicDock API",
        description="本地优先的多音源音乐搜索与下载工作台",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def auth_gate(request: Request, call_next):
        path = request.url.path
        if path in _DISABLED_DOC_PATHS:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        store: AuthStore | None = getattr(request.app.state, "auth_store", None)
        user = None
        if store is not None:
            token = request.cookies.get(COOKIE_NAME)
            if token:
                user = store.get_session_user(token)
        if user is not None:
            request.state.user = user

        if path.startswith("/static/"):
            if user is not None or path in _LOGIN_STATIC_PATHS:
                return await call_next(request)
            if path == "/static/index.html":
                return _login_page_response()
            return JSONResponse({"detail": "请先登录"}, status_code=401)

        if path == "/login":
            if user is not None:
                return RedirectResponse(url="/", status_code=302)
            return _login_page_response()

        if path == "/":
            if user is not None:
                return await call_next(request)
            return _login_page_response()

        if path in _PUBLIC_API_PATHS:
            return await call_next(request)

        if user is None:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "请先登录"}, status_code=401)
            return _login_page_response()

        return await call_next(request)

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        target = WEB_DIR / "index.html"
        if not target.exists():
            raise HTTPException(status_code=404, detail="前端文件缺失")
        return FileResponse(target)

    @app.get("/api/health")
    async def health(request: Request):
        return {
            "app": APP_NAME,
            "app_cn": APP_CN,
            "version": __version__,
            "sources": len(BY_KEY),
        }

    @app.get("/api/auth/status")
    async def auth_status(request: Request):
        store: AuthStore = request.app.state.auth_store
        initialized = store.has_admin()
        message = None if initialized else getattr(
            request.app.state,
            "auth_bootstrap_message",
            "尚未初始化管理员：请设置 MUSICDOCK_ADMIN_PASSWORD 后重启服务。",
        )
        return {"initialized": initialized, "message": message}

    @app.post("/api/auth/login")
    async def auth_login(request: Request, payload: LoginRequest):
        store: AuthStore = request.app.state.auth_store
        user = store.authenticate(payload.username, payload.password)
        if not user:
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        token = store.create_session(int(user["id"]))
        response = JSONResponse(public_user(user))
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=SESSION_TTL,
            httponly=True,
            samesite="lax",
            secure=cookie_secure(),
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request):
        store: AuthStore = request.app.state.auth_store
        store.delete_session(request.cookies.get(COOKIE_NAME))
        response = JSONResponse({"ok": True})
        response.delete_cookie(
            COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=cookie_secure(),
        )
        return response

    @app.get("/api/auth/me")
    async def auth_me(request: Request):
        user = getattr(request.state, "user", None)
        if not user:
            raise HTTPException(status_code=401, detail="请先登录")
        return public_user(user)

    def require_admin(request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None)
        if not user:
            raise HTTPException(status_code=401, detail="请先登录")
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="仅管理员可管理用户")
        return user

    @app.get("/api/admin/users")
    async def admin_list_users(request: Request):
        require_admin(request)
        store: AuthStore = request.app.state.auth_store
        return {"users": store.list_users()}

    @app.post("/api/admin/users", status_code=201)
    async def admin_create_user(request: Request, payload: UserCreateRequest):
        require_admin(request)
        store: AuthStore = request.app.state.auth_store
        try:
            user = store.create_user(
                payload.username,
                payload.nickname,
                payload.password,
                role="user",
            )
        except DuplicateUsername as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return public_user(user, include_id=True)

    @app.patch("/api/admin/users/{username}")
    async def admin_update_user(request: Request, username: str, payload: UserUpdateRequest):
        require_admin(request)
        store: AuthStore = request.app.state.auth_store
        try:
            user = store.update_user(
                username,
                nickname=payload.nickname,
                password=payload.password,
            )
        except UserNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return public_user(user, include_id=True)

    @app.get("/api/sources")
    async def sources():
        return {"sources": source_infos()}

    @app.get("/api/search")
    async def search(
        request: Request,
        q: str = Query(..., min_length=1, max_length=100),
        sources: str = "",
        limit: int = Query(12, ge=1, le=30),
    ):
        keys = [key.strip() for key in sources.split(",") if key.strip()] or None
        search_service: SearchService = request.app.state.search
        async with make_client() as client:
            return await search_service.search_all(client, q.strip(), keys, limit)

    @app.get("/api/search/stream")
    async def search_stream(
        request: Request,
        q: str = Query(..., min_length=1, max_length=100),
        sources: str = "",
        limit: int = Query(12, ge=1, le=30),
    ):
        keys = [key.strip() for key in sources.split(",") if key.strip()] or None
        search_service: SearchService = request.app.state.search

        async def event_generator():
            async with make_client() as client:
                try:
                    async for event in search_service.stream(client, q.strip(), keys, limit):
                        if await request.is_disconnected():
                            break
                        yield _sse(event)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    yield _sse({"type": "error", "message": f"搜索中断：{exc}"})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/tracks/check")
    async def tracks_check(request: Request, payload: TracksCheckRequest):
        if not payload.uids:
            raise HTTPException(status_code=400, detail="uids 不能为空")
        if len(payload.uids) > 50:
            raise HTTPException(status_code=400, detail="一次最多检查 50 首")
        if payload.quality not in QUALITY_VALUES:
            raise HTTPException(
                status_code=400, detail="quality 只能是 lossless、best 或 standard"
            )
        search_service: SearchService = request.app.state.search
        entries = [(uid, search_service.get(uid)) for uid in payload.uids]
        async with make_client() as client:
            results = await check_tracks(client, entries, payload.quality)
        return {"results": results}

    @app.get("/api/tracks/download")
    async def tracks_download(
        request: Request,
        uid: str = Query(...),
        quality: str = "lossless",
    ):
        if quality not in QUALITY_VALUES:
            raise HTTPException(
                status_code=400, detail="quality 只能是 lossless、best 或 standard"
            )
        search_service: SearchService = request.app.state.search
        track = search_service.get(uid)
        if track is None:
            raise HTTPException(status_code=404, detail=SEARCH_EXPIRED_REASON)

        client = make_client()
        prepared = None
        try:
            try:
                target = await resolve_target(client, track, quality)
            except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException) as exc:
                raise HTTPException(
                    status_code=409, detail="解析音频超时，请稍后重试"
                ) from exc
            except Exception as exc:
                raise HTTPException(status_code=409, detail=error_reason(exc)) from exc
            try:
                prepared = await open_audio_stream(client, target)
            except TrackUnavailable as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException) as exc:
                raise HTTPException(
                    status_code=409, detail="读取音频超时，请稍后重试"
                ) from exc
            except Exception as exc:
                raise HTTPException(status_code=409, detail=error_reason(exc)) from exc
            response = StreamingResponse(
                prepared.iter_bytes(),
                status_code=200,
                headers=prepared.headers,
                media_type=prepared.media_type,
            )
        except Exception:
            if prepared is not None:
                await prepared.aclose()
            else:
                await client.aclose()
            raise
        return response

    @app.get("/api/track/{uid:path}")
    async def track_detail(request: Request, uid: str):
        track = _require_track(request, uid)
        return {"track": track.to_dict()}

    @app.get("/api/lyrics/{uid:path}")
    async def lyrics(request: Request, uid: str):
        track = _require_track(request, uid)
        service: LyricsService = request.app.state.lyrics
        async with make_client() as client:
            payload = await service.get(client, track)
        return {"track": track.to_dict(), "lyrics": payload}

    @app.get("/api/preview/{uid:path}")
    async def preview(request: Request, uid: str):
        """试听代理：替浏览器补上 Referer/Range，避免第三方直链防盗链。"""
        track = _require_track(request, uid)
        source = get_source(track.source)
        client = make_client()
        upstream = None
        try:
            target = await asyncio.wait_for(
                source.resolve(client, track, prefer_lossless=False), timeout=20
            )
            headers = dict(target.headers or {})
            range_header = request.headers.get("range")
            if range_header:
                headers["Range"] = range_header
            upstream_request = client.build_request(
                "GET",
                target.url,
                headers=headers,
                timeout=httpx.Timeout(60.0, connect=15.0, read=60.0),
            )
            upstream = await client.send(upstream_request, stream=True)
            if upstream.status_code >= 400:
                raise HTTPException(
                    status_code=502,
                    detail=f"试听源返回 HTTP {upstream.status_code}",
                )
            passthrough = {}
            for key in ("content-type", "content-length", "content-range", "accept-ranges", "cache-control"):
                value = upstream.headers.get(key)
                if value:
                    passthrough[key] = value
            # 某些上游把 FLAC/MP3 标成 application/octet-stream，甚至把 FLAC 标成
            # audio/mpeg；按已解析出的真实扩展名覆盖，浏览器才能立刻走媒体解码。
            audio_type = _AUDIO_TYPES.get(str(target.ext or "").lower().lstrip("."))
            if audio_type:
                passthrough["content-type"] = audio_type
            if upstream.status_code == 206:
                passthrough.setdefault("accept-ranges", "bytes")

            async def body():
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                finally:
                    await upstream.aclose()
                    await client.aclose()

            return StreamingResponse(
                body(), status_code=upstream.status_code, headers=passthrough
            )
        except HTTPException:
            if upstream is not None:
                await upstream.aclose()
            await client.aclose()
            raise
        except Exception as exc:
            if upstream is not None:
                await upstream.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/downloads")
    async def enqueue_downloads(request: Request, payload: DownloadRequest):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有选择歌曲")
        if len(payload.items) > 100:
            raise HTTPException(status_code=400, detail="一次最多 100 首")
        search_service: SearchService = request.app.state.search
        manager: DownloadManager = request.app.state.manager
        tracks: list[Track] = []
        for item in payload.items:
            track = _resolve_item(search_service, item)
            if track and track.source in BY_KEY:
                tracks.append(track)
        if not tracks:
            raise HTTPException(status_code=404, detail="搜索结果已过期，请重新搜索")
        jobs = manager.enqueue(tracks, payload.quality)
        return {"jobs": jobs, "count": len(jobs)}

    @app.get("/api/downloads")
    async def download_snapshot(request: Request):
        manager: DownloadManager = request.app.state.manager
        return manager.snapshot()

    @app.delete("/api/downloads/{job_id}")
    async def cancel_download(request: Request, job_id: str):
        manager: DownloadManager = request.app.state.manager
        if not manager.cancel(job_id):
            raise HTTPException(status_code=404, detail="任务不存在或已结束")
        return {"canceled": job_id}

    @app.get("/api/events")
    async def events(request: Request):
        manager: DownloadManager = request.app.state.manager

        async def generator():
            queue = manager.subscribe()
            try:
                yield _sse({"type": "snapshot", "data": manager.snapshot()})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    yield _sse(event)
            finally:
                manager.unsubscribe(queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/library")
    async def library_list(
        request: Request,
        q: str = "",
        limit: int = Query(200, ge=1, le=1000),
    ):
        library: Library = request.app.state.library
        return {
            "items": library.list(limit=limit, query=q.strip()),
            "stats": library.stats(),
        }

    @app.delete("/api/library/{item_id}")
    async def library_delete(request: Request, item_id: int, delete_file: bool = True):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        if delete_file:
            path = Path(item["path"])
            suffix = path.suffix.lower().lstrip(".")
            if path.is_file() and suffix in _AUDIO_TYPES:
                try:
                    # Windows 上文件正在被播放器读或被杀毒扫描时会短暂锁住，
                    # remove_file 会退避重试；仍然失败就明确告诉前端，别只丢一个 500。
                    remove_file(path)
                except OSError as exc:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "文件正被其它程序占用（可能还在播放），"
                            "请先停止播放再删除。"
                            f"（{exc.strerror or exc}）"
                        ),
                    ) from exc
                # 同名的 .lrc 和封面图是归档时一起落的，删歌时一起收走；
                # 封面可能正被看图工具打开，删不掉就算了，不影响删歌。
                for extra in (".lrc", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
                    try:
                        remove_file(path.with_suffix(extra))
                    except OSError:
                        pass
        library.delete(item_id)
        return {"deleted": item_id}

    @app.get("/api/library/{item_id}/stream")
    async def library_stream(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="音频文件已被移动或删除")
        return _stream_file(path, request)

    @app.get("/api/library/{item_id}/download")
    async def library_download(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="音频文件已被移动或删除")
        filename = sanitize_filename(f"{item['artist_text']} - {item['title']}") + path.suffix.lower()
        return _stream_file(path, request, download_name=filename)

    @app.get("/api/library/{item_id}/lyrics")
    async def library_lyrics(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        lrc = ""
        source = ""
        if path.is_file():
            lrc_path = path.with_suffix(".lrc")
            if lrc_path.is_file():
                try:
                    lrc = lrc_path.read_text(encoding="utf-8")
                    source = "本地文件"
                except OSError:
                    lrc = ""
            if not lrc.strip():
                lrc = read_lyrics(path)
                source = "内嵌标签" if lrc else ""
        if not lrc.strip():
            # 下载时没配到歌词的，播放时再按标题 + 歌手在线找一次
            track = Track(
                source=str(item["source"]),
                source_id=str(item["source_id"]),
                title=str(item["title"]),
                artists=list(item["artists"]),
                album=str(item.get("album") or ""),
                duration=int(item.get("duration") or 0),
                cover_url=str(item.get("cover_url") or ""),
            )
            try:
                service: LyricsService = request.app.state.lyrics
                async with make_client() as client:
                    payload = await asyncio.wait_for(
                        service.get(client, track), timeout=15
                    )
                lrc = str(payload.get("lrc") or "")
                source = str(payload.get("source") or "") if lrc else ""
            except Exception:
                lrc = ""
        return {"lrc": lrc, "source": source, "matched": False}

    @app.get("/api/library/{item_id}/cover")
    async def library_cover(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        data = read_cover(path) if path.is_file() else b""
        if not data and item.get("cover_url"):
            async with make_client() as client:
                data = await fetch_image(client, str(item["cover_url"]))
        if not data:
            raise HTTPException(status_code=404, detail="这首没有可用封面")
        ext = cover_extension(data) or "jpg"
        filename = sanitize_filename(f"{item['artist_text']} - {item['title']}") + f".{ext}"
        quoted = quote(filename)
        return Response(
            content=data,
            media_type=cover_mime(ext),
            headers={
                "Content-Disposition": (
                    f'attachment; filename="cover.{ext}"; filename*=UTF-8\'\'{quoted}'
                )
            },
        )

    @app.post("/api/library/{item_id}/reveal")
    async def reveal_in_folder(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        if not path.exists():
            raise HTTPException(status_code=404, detail="文件不存在")
        if folder_mode() == "browser":
            try:
                return _folder_browser_payload(path.parent, highlight=path.name)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"无法读取目录：{exc}") from exc
        try:
            reveal_path(path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"无法打开文件夹：{exc}") from exc
        return {"ok": True}

    @app.get("/api/folder/file")
    async def folder_file(request: Request, name: str = Query(..., min_length=1)):
        library: Library = request.app.state.library
        root = Path(library.settings().get("save_dir", MUSIC_DIR)).expanduser()
        if (
            name in {".", ".."}
            or "/" in name
            or "\\" in name
            or "\x00" in name
            or Path(name).is_absolute()
        ):
            raise HTTPException(status_code=400, detail="非法文件名")
        try:
            root_resolved = root.resolve(strict=True)
            resolved = (root / name).resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="文件不存在") from exc
        if not resolved.is_relative_to(root_resolved):
            raise HTTPException(status_code=403, detail="文件不在下载目录内")
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return _stream_file(resolved, request)

    @app.post("/api/open-folder")
    async def open_music_folder(request: Request):
        library: Library = request.app.state.library
        folder = Path(library.settings().get("save_dir", MUSIC_DIR)).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"无法读取目录：{exc}") from exc
        if folder_mode() == "browser":
            try:
                return _folder_browser_payload(folder)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"无法读取目录：{exc}") from exc
        try:
            open_folder(folder)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"无法打开文件夹：{exc}") from exc
        return {"ok": True, "path": str(folder)}

    @app.post("/api/playlist")
    async def playlist(request: Request, payload: PlaylistRequest):
        search_service: SearchService = request.app.state.search
        async with make_client() as client:
            try:
                result = await fetch_playlist(client, payload.url.strip())
            except SourceError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        tracks = result.pop("_tracks", [])
        search_service.remember(tracks)
        return result

    @app.get("/api/settings")
    async def get_settings(request: Request):
        library: Library = request.app.state.library
        values = library.settings()
        return {
            "save_dir": values.get("save_dir", str(MUSIC_DIR)),
            "concurrency": int(values.get("concurrency", "2") or 2),
            "mirror_enabled": mirrors.mirror_available(),
            "quality_pref": values.get("quality_pref", "lossless"),
            "music_dir": str(MUSIC_DIR),
            "version": __version__,
        }

    @app.put("/api/settings")
    async def update_settings(request: Request, payload: SettingsUpdate):
        library: Library = request.app.state.library
        updates: dict[str, str] = {}
        if payload.save_dir is not None:
            folder = Path(payload.save_dir).expanduser()
            if not folder.is_absolute():
                raise HTTPException(status_code=400, detail="请填写绝对路径")
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / ".musicdock-write-test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"目录不可写：{exc}") from exc
            updates["save_dir"] = str(folder)
        if payload.concurrency is not None:
            updates["concurrency"] = str(payload.concurrency)
        if payload.mirror_enabled is not None:
            mirrors.set_enabled(payload.mirror_enabled)
            updates["mirror_enabled"] = "1" if payload.mirror_enabled else "0"
        if payload.quality_pref is not None:
            if payload.quality_pref not in {"lossless", "best", "standard"}:
                raise HTTPException(status_code=400, detail="未知的音质偏好")
            updates["quality_pref"] = payload.quality_pref
        library.save_settings(updates)
        values = library.settings()
        return {
            "save_dir": values.get("save_dir"),
            "concurrency": int(values.get("concurrency", "2") or 2),
            "mirror_enabled": mirrors.mirror_available(),
            "quality_pref": values.get("quality_pref", "lossless"),
            "restart_required": payload.concurrency is not None,
        }

    return app


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _host_music_path(folder: Path) -> str | None:
    raw = os.environ.get("MUSICDOCK_HOST_MUSIC_DIR", "").strip()
    if not raw:
        return None
    try:
        relative = folder.resolve().relative_to(MUSIC_DIR.resolve())
    except (OSError, ValueError):
        return None
    return str(Path(raw).expanduser() / relative)


def _folder_browser_payload(folder: Path, highlight: str | None = None) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for child in sorted(folder.iterdir(), key=lambda path: path.name.casefold()):
        if child.is_symlink() or not child.is_file():
            continue
        stat = child.stat()
        entries.append(
            {
                "name": child.name,
                "size": stat.st_size,
                "mtime": int(stat.st_mtime),
            }
        )
    payload: dict[str, Any] = {
        "ok": True,
        "mode": "browser",
        "path": str(folder),
        "host_path": _host_music_path(folder),
        "entries": entries,
    }
    if highlight:
        payload["highlight"] = highlight
    return payload


def _require_track(request: Request, uid: str) -> Track:
    search_service: SearchService = request.app.state.search
    track = search_service.get(uid)
    if not track:
        raise HTTPException(status_code=404, detail="结果已过期，请重新搜索")
    return track


def _resolve_item(search_service: SearchService, item: dict[str, Any]) -> Track | None:
    uid = str(item.get("uid") or "")
    if uid:
        cached = search_service.get(uid)
        if cached:
            return cached
    if item.get("source") and item.get("source_id"):
        return Track.from_dict(item)
    return None


def _stream_file(
    path: Path, request: Request, download_name: str | None = None
) -> StreamingResponse | FileResponse:
    size = path.stat().st_size
    media_type = _AUDIO_TYPES.get(path.suffix.lower().lstrip("."), "application/octet-stream")
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(size)}
    if download_name:
        headers["Content-Disposition"] = (
            f"attachment; filename=\"download{path.suffix.lower()}\"; "
            f"filename*=UTF-8''{quote(download_name)}"
        )
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            path,
            media_type=media_type,
            headers=headers,
        )
    parsed = _parse_range(range_header, size)
    if not parsed:
        return StreamingResponse(
            iter(()),
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )
    start, end = parsed
    length = end - start + 1
    return StreamingResponse(
        _iter_file(path, start, end),
        status_code=206,
        media_type=media_type,
        headers={
            **headers,
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        },
    )


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    match = re.match(r"bytes=(\d*)-(\d*)", header.strip())
    if not match:
        return None
    start_text, end_text = match.groups()
    if start_text == "" and end_text == "":
        return None
    if start_text == "":
        suffix = int(end_text)
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    if start >= size or start > end:
        return None
    return start, min(end, size - 1)


def _iter_file(path: Path, start: int, end: int):
    remaining = end - start + 1
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(256 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


app = create_app()
