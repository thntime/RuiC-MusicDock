# Docker 部署

MusicDock 可以打包成单进程 Python 容器。上游源码不依赖 ffmpeg、Node.js 或外部数据库。

## 镜像

- Docker Hub：`thntime/ruic-musicdock`。
- 每次成功发布都会同时推送四段版本号（如 `1.1.0.1`）和 `latest`；GitHub tag 为 `v1.1.0.1`。
- 只构建 `linux/amd64`，不发布 GHCR。
- 服务已启用全站登录和管理员用户管理。首次启动（`users` 表为空）时必须提供 `MUSICDOCK_ADMIN_PASSWORD`（至少 8 位，不写进仓库）；`MUSICDOCK_ADMIN_USERNAME` 默认 `admin`，`MUSICDOCK_ADMIN_NICKNAME` 默认 `管理员`。未设置时不会创建管理员，登录页和日志会提示。默认只绑定宿主机 `127.0.0.1`；如要开放到其他机器，请同时使用 HTTPS 并评估网络边界。

## 本地构建

```bash
docker compose up -d --build
curl -fsS http://127.0.0.1:8765/api/health
```

仓库里的 `docker-compose.yml` 使用本机构建镜像 `thntime/ruic-musicdock:local`，容器内监听 `0.0.0.0:8765`，宿主机只映射到 `127.0.0.1:8765`。

首次启动前，在 compose 的 `environment` 中补上 `MUSICDOCK_ADMIN_USERNAME`、`MUSICDOCK_ADMIN_PASSWORD`（至少 8 位）和可选的 `MUSICDOCK_ADMIN_NICKNAME`；变量只在空用户表时生效，之后改密请在管理员页操作。

停止：`docker compose down`。曲库和下载分别保存在仓库下的 `./data` 和 `./music`。

## 数据与备份

- `/data`：`library.db`、缓存。
- `/music`：下载的音频、歌词和封面。

备份前先停止容器，再把 `./data` 和 `./music` 两个目录一起打包；恢复时解压回原位，再启动容器。

```bash
docker compose stop
tar -czf musicdock-backup-$(date +%Y%m%d-%H%M%S).tar.gz data music
docker compose start
```

## 生产 compose 示例

生产环境应固定版本，不使用 `build`，也不挂 Docker socket：

```yaml
services:
  musicdock:
    image: thntime/ruic-musicdock:1.1.0.8
    container_name: musicdock
    restart: unless-stopped
    ports:
      - "3400:8765"
    volumes:
      - ./data:/data
      - ./music:/music
    environment:
      MUSICDOCK_HOST: "0.0.0.0"
      MUSICDOCK_PORT: "8765"
      MUSICDOCK_HOME: "/data"
      MUSICDOCK_MUSIC_DIR: "/music"
      MUSICDOCK_HOST_MUSIC_DIR: "/data/music-server/music"
      MUSICDOCK_ADMIN_USERNAME: "admin"
      MUSICDOCK_ADMIN_PASSWORD: "${MUSICDOCK_ADMIN_PASSWORD:?请设置初始管理员密码}"
      MUSICDOCK_ADMIN_NICKNAME: "管理员"
      MUSICDOCK_COOKIE_SECURE: "0"
      TZ: "Asia/Shanghai"
```

### 登录与初始管理员

- 用户表为空时，`MUSICDOCK_ADMIN_PASSWORD` 至少 8 位才会创建唯一管理员；没有默认口令，密码太短或变量缺失时不会建号，登录页和日志会给出原因，服务仍会启动。
- 已有用户后忽略管理员环境变量。登录后在右上角显示当前昵称和「退出」；管理员进入「用户」页可添加普通用户、改昵称和重置密码，用户名创建后不可改。
- 登录状态用服务端会话和 Cookie（`HttpOnly; SameSite=Lax; Path=/`，7 天有效，存 SQLite）。当前 HTTP 示例不设 `Secure`；HTTPS 部署设 `MUSICDOCK_COOKIE_SECURE=1`。
- 除登录页、登录接口、登录静态资源与 `/api/health` 外，页面和 API 都需要登录；`/api/health` 只返回 app、app_cn、version、sources。

### MoviePilot 只读曲目接口

- `POST /api/tracks/check`：请求 `{"uids":["..."],"quality":"lossless"}`，最多 50 首；返回每首的 `uid`、`available`、`quality`、`ext`、`size`、`bitrate`、`reason`。单首失败只影响该首，其余照常返回。
- `GET /api/tracks/download?uid=<urlencoded>&quality=lossless`：流式返回整曲，设置音频 `Content-Type` 和可得的 `Content-Length`。uid 过期 404、不可下载 409，错误为带中文原因的 JSON。
- 两个接口都要求登录 Cookie；`quality` 仅接受 `lossless`、`best`、`standard`，分别沿用正式下载的 `prefer_lossless` 解析路径。它们不调用试听 `/api/preview`，不入下载队列、不写曲库、不写 `music/`、不生成封面或歌词；整曲由调用方落盘。uid 只来自 `/api/search` 的进程内缓存，预检和下载不延长缓存。

### 打开目录

Docker 里没有桌面时（无 `DISPLAY`/`WAYLAND_DISPLAY` 或没有 `xdg-open`），"打开目录"、"打开下载目录"和曲库里的"在文件夹中显示"不会调用 `xdg-open`，而是在页面弹出"下载目录"面板：显示容器内路径、可选宿主机路径、`save_dir` 直接文件和下载入口。

`save_dir` 要填容器内路径（如 `/music`），不是宿主机路径。宿主机路径由 `MUSICDOCK_HOST_MUSIC_DIR` 提供；thntime.fun 上是 `/data/music-server/music`。需要强制模式时设 `MUSICDOCK_FOLDER_MODE=browser|native`。Windows/macOS 桌面端的系统文件管理器行为不变。

## 升级与回滚

1. 备份当前 compose 文件和 `data`、`music`。
2. 把 `image` 的版本改成新的四段 tag，执行 `docker compose pull && docker compose up -d`。
3. 检查 `docker compose ps` 为 healthy，并请求 `http://127.0.0.1:3400/api/health` 确认 `version`。
4. 回滚时把 `image` 改回旧 tag，再执行 `docker compose up -d`；数据卷保持不动。

升级或回滚失败时，恢复 compose 备份并重新 `docker compose up -d`。

## thntime.fun 实例

家庭服务器部署目录是 `/data/music-server/`，容器名 `musicdock`，宿主端口 `3400` 映射容器 `8765`，入口 `http://thntime.fun:3400`。目录内另有 `README.md` 记录本次镜像 digest 和维护命令。

## 发布验证

- 2026-12-17：`v1.1.0.0` 已通过 GitHub Actions 测试、Docker 构建与 smoke，推送 Docker Hub `1.1.0.0` 与 `latest`（digest `sha256:256bc77d673637a4803a804ea043bd2975befe1abf2064facb998b6c265167e4`），并创建同名 GitHub Release。
- 2026-12-17：`v1.1.0.1` 已部署到 thntime.fun 的 `/data/music-server/`（digest `sha256:672d5753a8b0b9adb25bd00771c232d2b5d7334258abb7799e367ae9b97beada`），本机与公网 `/api/health` 均为 200 且 version=1.1.0.1；强制重建容器后数据保持。线上入口已按用户要求改为 `http://thntime.fun:3400`。
- 2026-12-18：`v1.1.0.12` 由 Release 运行 `50206684968` 发布（digest `sha256:d292f5715796cfa597d8e89fc1803f4a5f0bf08df848542451a68ddab77f1e51`）；部署前冷备 `musicdock-backup-20261218-101231.tar.gz` 与 `docker-compose.yml.bak-20261218-101231`，切换后容器 healthy、health=1.1.0.12。未登录 check/download 均 401；管理员登录后 check 返回 320K MP3、整曲流 12,812,205 字节、mutagen 可读 320.28 秒；`/api/library` 统计仍为 2 首 / 63,839,627 字节，`music/` 6 个文件清单不变。
