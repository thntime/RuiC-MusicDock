# MusicDock 交付进度

- 目标：fork `HRuiCcc/RuiC-MusicDock` 到 `thntime`，Docker 化、自动发版到 Docker Hub、同步上游，并把 `1.1.0.1` 部署到 `thntime.fun` 的 `/data/music-server/`（宿主 8765）。
- 顺序：Docker/文档 → 版本策略与测试 → release/sync 工作流 → 真实发版与反向验证 → 服务器上线。
- 最大风险：本机没有 Docker，容器与 Actions 只能由 GitHub ubuntu runner 真构建；线上机器不能再碰除 `/data/music-server/` 和 ufw 8765 之外的东西。
- 2026-12-17 17:09：旧阻塞记录已挪到 `E:\workspace\zxl_workspace\RuiC-MusicDock-blocked-archive-20261217-1709`；fork 已建，`main=c993ebc`，56 条基线测试通过，Actions 与两个 Docker Hub secret 已就绪。
- 已完成 Dockerfile、compose、`.dockerignore`、`docs/DOCKER.md`；本地 `pytest -q` = 67 passed（新增 11 条版本策略测试），`actionlint` 无报错。
- 已完成 `release_policy.py`、`sync_upstream.py`、`release.yml`、`sync-upstream.yml`；本地临时 Git 仓库验证了正常合并、仅版本文件冲突、其他文件冲突、测试失败后中止四条路径。
- 2026-12-17 17:19：初始提交 `2947118` 推送后，Release 运行 `50019042475` 成功；`v1.1.0.0` tag 指向 `2ef64cb`，GitHub Release 已创建，Docker Hub `1.1.0.0` 与 `latest` 的 digest 都是 `sha256:256bc77d673637a4803a804ea043bd2975befe1abf2064facb998b6c265167e4`；smoke 日志显示 health 版本 1.1.0.0，重建容器后探测文件仍在。
- 2026-12-17 17:20：首次 sync-upstream 运行 `50019436237` 失败：merge 前没配 Git 身份，exit 128；main 和 tag 未变，自动创建了 issue #1，说明失败信号生效。修复是把 git config 步骤提前。
- 2026-12-17 17:23：修复后 sync 运行 `50019700620` 成功，把临时分支 `test/upstream-sim-normal`（文档提交）合入 main 并显式触发 Release；Release 运行 `50019764218` 产出 `v1.1.0.1`（tag 指向 `96df67f`）和同名 Release，Docker Hub `1.1.0.1`/`latest` 当时 digest 为 `sha256:51df550e1c4cde36195ce89373c5374dde85eb89a5c6ab320807effd250a999c`。临时分支已删除，issue #1 已带修复说明关闭。
- 2026-12-17 17:25：手动重跑 Release（运行 `50020116648`）得到 `resume=true`、未新增 tag/提交，但重新构建并覆盖了 `1.1.0.1`/`latest` 的 digest（变为 `sha256:672d5753a8b0b9adb25bd00771c232d2b5d7334258abb7799e367ae9b97beada`），暴露“已完成重跑仍重建镜像”的缺陷。已在 release.yml 加完成态检查：resume 且 Release 已存在时跳过构建、推送和发布；并修正 1.1.0.1 Release 的 digest 记录。
- 2026-12-17 17:27：修复提交 `eef6f3a` 推送后，Release 运行 `50020522105` 产出 `v1.1.0.2`（tag 指向 `861ea9b`），digest 为 `sha256:5b9773f72bb2f786b5002534751b0bc4b40e01c20ae99f36d293dc1d356eab78`。
- 2026-12-17 17:28：手动重跑 Release（运行 `50020759630`）显示 `version=1.1.0.2`、`resume=true`，命中 `already released; skip build and push`，后续构建/推送/发布步骤全部跳过；Docker Hub digest 保持 `5b9773...`，未新增 tag 或提交。
- 2026-12-17 17:29：手动运行 sync-upstream（运行 `50020897342`）在真实上游无更新时输出 `up_to_date`，任务绿，tag 数保持 5 个，未触发 Release。
- 2026-12-17 17:31：在目标机 `/data/music-server/` 写入 compose（sha256 `6b8c977c...`，另存 `docker-compose.yml.bak-20261217-1730`），拉取并启动 `thntime/ruic-musicdock:1.1.0.1`，镜像 RepoDigest 为 `sha256:672d5753...`。容器 `musicdock` healthy；本机与公网 `http://thntime.fun:8765/api/health` 均为 200 且 version=1.1.0.1；`/` 为 200，`data/library.db` 28672 字节；`force-recreate` 后 `/music/.deploy-check` 仍在、数据库大小和 mtime 未变；探测文件已删；ufw 放行 8765/tcp；日志无 traceback；容器总数 29→30，最新创建者只有 musicdock。已写 `/data/music-server/README.md`（digest、启停、备份、升级、回滚）。
- 下一步：把上线记录和 docs/DOCKER.md 部署记录提交；确认最终 tag/Release/health 状态并收尾。
- 2026-12-17 17:38：按用户要求把线上宿主端口从 8765 改为 3400。变更前备份 `/data/music-server/docker-compose.yml` 为 `docker-compose.yml.bak-20261217-173732`，只改端口映射为 `"3400:8765"`（容器内仍 8765）。`docker compose up -d` 重建后 `musicdock` healthy，`http://127.0.0.1:3400/api/health` 与 `http://thntime.fun:3400/api/health` 均 200 且 version=1.1.0.1，首页 200；本机 8765 无监听、公网 8765 超时；ufw 已删除 8765 规则、保留 3400 规则；重建前后 `data/library.db` 均为 28672 字节且 mtime 不变，`/music/.port-change-check` 重建后仍在并已删除。服务器 README 与 docs/DOCKER.md 的线上端口说明已同步。
- 2026-12-17 17:57：用户报告线上试听失败。日志是 `GET /api/preview/netease%3A4877413` 返回 502；线上实测网易云官方播放 API 对该曲返回 `url=null, code=-110, fee=1`，外链兜底返回 `text/html`，但 GD 公开镜像能解析同曲 FLAC。根因是 `api.preview` 用 `prefer_lossless=False` 调 `resolve`，而 `NeteaseSource.resolve` 只在 `prefer_lossless=True` 时才尝试镜像。已修为试听在官方/外链失败后也走公开镜像兜底，并让 preview 按 `target.ext` 返回正确 `audio/*` MIME 与 `Accept-Ranges`。新增 `tests/test_netease_preview.py` 4 条回归测试，全套 71 passed。待发版部署后做浏览器实测。
- 2026-12-17 18:00：试听修复经 Release 运行 `50026381127` 发成 `v1.1.0.5`（71 passed，digest `sha256:1e3dc4adb8f5d08f070e9cbc840fd8e1352a60d162ce489df504f910e917d417`）；18:01 备份 compose 到 `docker-compose.yml.bak-20261217-180115` 后升级生产。实测原先 502 的 `netease:4877413` 返回 206 `audio/flac`，无头 Edge 中 `currentTime>0`、无错误 toast。
- 2026-12-17 18:05：扩大浏览器抽测发现 `kuwo:152809941` 虽返回 206，但 `audio` 报 `DEMUXER_ERROR_COULD_NOT_OPEN`。根因：酷我 320k 接口返回 `format=mgg` + `ekey` 的加密容器，`kuwo.py` 把它强行当 mp3；请求 `128kmp3` 返回的才是正常 `ID3` MP3。已修为遇到 `mgg/mflac` 等未知格式直接跳过，并让无损下载也可降到 128K；新增 `tests/test_kuwo_preview.py` 5 条测试，全套 76 passed。其他抽测：5sing、Audius、ccmixter、jamendo、FMA 可播；酷我的 ogg/aac/mp3 正常结果可播。待发下一版并部署验证酷我。
- 2026-12-17 18:13：酷我修复发成 `v1.1.0.6`（digest `sha256:679b91fe58533068e249924d6d883bdc826359619e4df5e9291149cb3e32fe18`，76 passed），备份 `docker-compose.yml.bak-20261217-181314` 后部署。浏览器复测 `kuwo:152809941` 1.1 秒开始播放（128K MP3），`kuwo:487293684`（ogg）、5sing、Audius 也都播放成功；但重启后网易云仍 502，因为 GD 镜像此时返回 Cloudflare 521。
- 2026-12-17 18:17：发现网易云官方播放 API 加公开 PC Cookie（`os=pc; appver=8.9.70`）后，付费曲也返回 45 秒官方试听 URL（`br=128008, size=721023`，HTTP 206），无需依赖外部镜像。已让 `prefer_lossless=False` 的试听请求带该 Cookie，下载路径不带 Cookie（避免把 45 秒试听当整首歌）；镜像仍保留为兜底。新增 Cookie 回归断言，全套 77 passed。待发下一版并部署验证。

2026-12-17 19:25 目录面板任务 0 开工回执
- 目标：Docker 无桌面时把目录入口改成网页目录面板，桌面端保留原行为。
- 顺序：能力判断/后端载荷 → 前端弹窗 → 测试反向验证 → 发版部署。
- 基线：main 7bd36b3（v1.1.0.7），工作区干净，pytest 77 passed，0 failed，0 skipped。
- 线上：3400 端口 health=1.1.0.7，musicdock healthy，library count=0。
- 证据：容器无 xdg-open、无 DISPLAY/WAYLAND；挂载 data→/data、music→/music；open-folder 返回 500。
- 范围：只改白名单文件与 /data/music-server 的 compose/README；不动其他容器、端口、网络、上游。
- 最大风险：把浏览器目录做成任意路径文件浏览器，必须限制到 save_dir 直接文件并挡住穿越/符号链接。
- 19:33 已完成：`platform_utils.folder_mode` 自动/强制判断；browser 模式 open-folder、reveal 返回目录载荷；`/api/folder/file` 支持 Range 并限制 save_dir 直接文件；前端目录面板、复制路径、下载链接、highlight 已接入 4 个入口。
- 19:33 测试：新增 `tests/test_folder_browser.py` 10 条（含无 xdg-open 自动 browser、native 回退、列表、reveal、Range、穿越、符号链接逃逸），全套 87 passed；本地无头 Edge 四个入口均弹面板、无“无法打开目录”toast、可下载 ui-check.mp3，reveal 高亮通过。
- 23:07 用户反馈“下载是图片、曲库不能播放”。核查：`/api/library/1/cover` 返回 200 `image/png` 112257 字节，`/stream` 返回 206 `audio/flac` 32107090 字节；线上日志无 stream 请求，无头 Edge 点播放按钮 206 且 currentTime=2.68s。根因是旧下箭头实际是“下载专辑封面”，歌名/封面本身也不可点。
- 23:07 修复：新增 `GET /api/library/{id}/download`（attachment、UTF-8 文件名、Range）；曲库下箭头改“下载歌曲”，封面按钮改图片图标；点歌名/封面可播放/暂停；补 5 按钮列宽与窄屏 grid。新增 `tests/test_library_download.py` 2 条，全套 89 passed；待发 1.1.0.9。

2026-12-17 23:32 登录与用户管理任务 0 开工回执
- 目标：全站加登录与管理员用户管理，公网 MusicDock 只对持账号者开放。
- 顺序：账号/密码/会话底座 → 全站上锁与登录页 → 管理员用户管理 → 测试与浏览器验收 → 文档。
- 基线：HEAD ee1c3f7（v1.1.0.9），工作区干净，pytest 89 passed，0 failed，0 skipped；无鉴权实现。
- 约束：不改版本/工作流/线上；只改白名单；现有 89 条业务断言保留。
- 最大风险：漏保护一条路由或旧会话；密码/会话泄露；改动破坏现有曲库与 SSE/音频。
- 已完成任务 1：新增 `musicdock/auth.py`（users、sessions 表，scrypt 加盐慢哈希，7 天服务端会话，空库环境变量种子管理员）；`/api/auth/login|logout|me|status` 已接入，旧库原地升级。
- 已完成任务 2：中间件保护页面与 `/api/*`，关闭 `/docs`、`/openapi.json`，`/api/health` 仅留 app、app_cn、version、sources；新增 `web/login.html|login.css|login.js`，顶栏显示昵称与退出，API、两个 EventSource、音频/封面错误在 401 时回登录页。
- 已完成任务 3：管理员接口 `GET/POST /api/admin/users` 与 `PATCH /api/admin/users/{username}`，用户页可新增、改昵称、重置密码；普通用户 403、匿名 401，角色字段不可提权，改密清该用户会话。
- 测试：新增 `tests/test_auth.py` 23 条，旧用例经 conftest 登录夹具保持 89 条断言；全量 112 passed、0 failed、0 skipped。反向验证：临时把 `/api/settings` 加入公开路径，匿名用例出现 `assert 200 == 401` 失败；还原后单条及全量转绿。
- 浏览器验收（Playwright，临时库）：匿名 `/` 显示登录表单；错密码提示；管理员登录、新增 u1、改昵称小明与重置密码、退出；旧密码失败、新密码登录成功且普通用户无用户入口；API 与两个 EventSource 会话失效均回 `/login`；390px 无横向溢出，page errors 为空。
- 文档：`README.md`、`docs/DOCKER.md` 已补首次管理员变量、登录/退出/改密、HTTP Cookie 限制；未 commit/push、未发版、未改线上；无受阻项。
- 2026-12-18 09:00 用户要求提交、推送、打包并升级上线；本地复跑 112 passed、0 failed、0 skipped，`git diff --check` 通过。按现有 `release.yml` 自动发下一版，生产先备份 compose/数据/说明再切换，管理员变量仅空库生效。
- 2026-12-18 09:12 用户反馈“歌词加载不出来”。复现：`/api/library/1/lyrics` 200 返回本地 LRC 1378 字，前端解析 68 行，但首行时间 00:44.420，15 秒时 `syncLyrics` 得 index=-1 不更新文案，停在“正在加载歌词…”。修复：无当前行（前奏/回退）显示“♪ 前奏…”，新增 `tests/test_lyrics_ui.py` 前端回归；全量 113 passed。

2026-12-18 MoviePilot 只读预检与整曲流任务 0 开工回执
- 目标：给 MoviePilot 新增同一登录态下的只读预检与整曲流接口，不写 MusicDock 曲库。
- 顺序：基线核对 → 公共解析/小请求探测 → 两个接口与本地假上游测试 → 反向验证 → 发版部署验收。
- 基线：main `a20b37b`（tag `v1.1.0.11`），工作区干净，`python -m pytest -q` 为 113 passed、0 failed、0 skipped。
- 最大风险：预检或流式接口意外走下载队列、落盘或写库；错误返回 200 HTML 或泄露上游直链；误伤现有 113 条行为。
- 已完成任务 1：新增 `musicdock/track_service.py` 与 `POST /api/tracks/check`、`GET /api/tracks/download`；同一 `source.resolve(..., prefer_lossless=quality != "standard")` 路径，预检用 Range 小请求验证音频头，下载流式转发整曲；不经过 preview、下载队列、曲库或任何落盘逻辑。
- 测试：新增 `tests/test_tracks_api.py` 6 条（本地假上游，覆盖 401、过期 uid、单首失败隔离、成功流、320K/128K 降级、standard/best、曲库/目录/队列不变、未调用 preview）；全量 `python -m pytest -q` = 119 passed、0 skipped。
- 反向验证：临时把 `prefer_lossless = quality != "standard"` 改成 `quality == "standard"`，新增测试 3 failed、3 passed；还原后新增测试 6 passed。
- 本地真实 HTTP（uvicorn + 本地假上游）：check 200（flac/wav，size 32044）；download 200 `audio/wav`，Content-Length 32044，落盘文件 32044 字节，`wave` 读取时长 2.0 秒，临时文件已删；曲库计数 0→0，`music/` 文件 0→0，上游请求仅 `/kuwo`、`/audio.wav`。
- 任务 2 发布：功能提交 `08c4d93` 推送 main 后，Release 运行 `50206684968` 全步骤成功；产出 tag/Release `v1.1.0.12`、发布提交 `829f341`，Docker Hub 镜像 `thntime/ruic-musicdock:1.1.0.12` digest `sha256:d292f5715796cfa597d8e89fc1803f4a5f0bf08df848542451a68ddab77f1e51`。
- 上线：备份 `docker-compose.yml.bak-20261218-101231` 与冷备 `musicdock-backup-20261218-101231.tar.gz`（63,933,274 字节，含 `data/library.db` 与 6 个 music 文件）；compose 仅 image 行从 1.1.0.11 改到 1.1.0.12，pull/up 后 `docker compose ps` 为 healthy，`/api/health` 为 1.1.0.12（公网 health 200，未登录 check/download 均 401）。
- 登录验收：发现 `.env` 仍是初始密码、登录 401；用户提供当前密码后已将 `.env` 同步为当前密码（600）并确认仅从 `.env` 登录 200。`/api/library` 统计前后均为 `{count:2,size:63839627}`，ID 集合 `[1,2]` 一致；`music/` 6 个文件与 manifest 前后一致（sha256 `745fe148bd2bb7f623fa00cf90134edc408b4c05b39789b5086ca3c7fcaf7f0a`）。
- 线上整曲：check `audius:6RN8l` 返回 available=true、quality=320k、ext=mp3、size=12812205、bitrate=320；download 200、`audio/mpeg`、Content-Length 与文件大小均 12812205，mutagen 读取 `audio/mp3` 时长 320.28 秒；验证临时目录与 `/tmp` 结果文件已删，曲库统计/文件清单未变。
- 本次进度与部署记录提交只改文档，按现有 release.yml 将自动发布 `v1.1.0.13`（同代码，仅版本/文档）；随后部署 1.1.0.13 并复核 health，最终线上版本以实际部署为准。
