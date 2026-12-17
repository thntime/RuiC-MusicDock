# MusicDock 交付进度

- 目标：fork `HRuiCcc/RuiC-MusicDock` 到 `thntime`，Docker 化、自动发版到 Docker Hub、同步上游，并把 `1.1.0.1` 部署到 `thntime.fun` 的 `/data/music-server/`（宿主 8765）。
- 顺序：Docker/文档 → 版本策略与测试 → release/sync 工作流 → 真实发版与反向验证 → 服务器上线。
- 最大风险：本机没有 Docker，容器与 Actions 只能由 GitHub ubuntu runner 真构建；线上机器不能再碰除 `/data/music-server/` 和 ufw 8765 之外的东西。
- 2026-12-17 17:09：旧阻塞记录已挪到 `E:\workspace\zxl_workspace\RuiC-MusicDock-blocked-archive-20261217-1709`；fork 已建，`main=c993ebc`，56 条基线测试通过，Actions 与两个 Docker Hub secret 已就绪。
- 已完成 Dockerfile、compose、`.dockerignore`、`docs/DOCKER.md`；本地 `pytest -q` = 67 passed（新增 11 条版本策略测试），`actionlint` 无报错。
- 已完成 `release_policy.py`、`sync_upstream.py`、`release.yml`、`sync-upstream.yml`；本地临时 Git 仓库验证了正常合并、仅版本文件冲突、其他文件冲突、测试失败后中止四条路径。
- 下一步：提交并推送 main，等待首版 v1.1.0.0 的 Actions 运行；之后制造一次文档变更拿 v1.1.0.1，再上线。
