"""MusicDock 四段版本号决策与版本文件读写。"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_VERSION_FILE = ROOT / "musicdock" / "_version.py"

_NUMERIC_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")
_VERSION_ASSIGN = re.compile(
    r'^(?P<prefix>__version__\s*=\s*")(?P<value>[^"]+)(?P<suffix>")[ \t]*$',
    re.MULTILINE,
)


class VersionError(ValueError):
    """版本号不符合 a.b.c 或 a.b.c.d 的数字格式。"""


def parse_version(value: str) -> tuple[int, int, int, int]:
    match = _NUMERIC_VERSION.fullmatch(value.strip())
    if not match:
        raise VersionError(f"版本号必须是纯数字 a.b.c 或 a.b.c.d：{value!r}")
    major, minor, patch, revision = match.groups()
    return int(major), int(minor), int(patch), int(revision or 0)


def version_base(value: str) -> tuple[int, int, int]:
    return parse_version(value)[:3]


def is_four_part(value: str) -> bool:
    return len(value.split(".")) == 4 and _NUMERIC_VERSION.fullmatch(value) is not None


def next_version(source_version: str, tags: list[str]) -> str:
    """按上游三位版本和已有的四段 tag 算出下一版本。"""

    base = version_base(source_version)
    releases: list[tuple[int, int, int, int]] = []
    for raw_tag in tags:
        tag = raw_tag.strip()
        if not tag.startswith("v") or tag[1:].count(".") != 3:
            continue
        try:
            releases.append(parse_version(tag[1:]))
        except VersionError:
            continue

    if not releases:
        revision = 0
    else:
        latest = max(releases)
        revision = latest[3] + 1 if latest[:3] == base else 0
    return f"{base[0]}.{base[1]}.{base[2]}.{revision}"


def plan_release(
    source_version: str,
    tags: list[str],
    head_tags: list[str] | tuple[str, ...] = (),
) -> tuple[str, bool]:
    """返回（目标版本，是否为已有发布提交的重跑续做）。"""

    version_base(source_version)
    if is_four_part(source_version) and f"v{source_version}" in head_tags:
        return source_version, True
    return next_version(source_version, tags), False


def read_source_version(path: Path = DEFAULT_VERSION_FILE) -> str:
    text = Path(path).read_text(encoding="utf-8")
    match = _VERSION_ASSIGN.search(text)
    if not match:
        raise VersionError(f"找不到 __version__ 赋值：{path}")
    value = match.group("value")
    parse_version(value)
    return value


def write_source_version(version: str, path: Path = DEFAULT_VERSION_FILE) -> None:
    parse_version(version)
    target = Path(path)
    text = target.read_text(encoding="utf-8")
    updated, count = _VERSION_ASSIGN.subn(
        lambda match: f"{match.group('prefix')}{version}{match.group('suffix')}",
        text,
        count=1,
    )
    if count != 1:
        raise VersionError(f"找不到 __version__ 赋值：{path}")
    target.write_text(updated, encoding="utf-8", newline="\n")


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["plan"]:
        source_version = read_source_version()
        tags = _git("tag", "--list", "v*").splitlines()
        head_tags = _git("tag", "--points-at", "HEAD").splitlines()
        version, resume = plan_release(source_version, tags, head_tags)
        print(f"version={version}")
        print(f"resume={'true' if resume else 'false'}")
        return 0
    if len(args) == 2 and args[0] == "set":
        write_source_version(args[1])
        return 0
    print("用法：release_policy.py plan | set <version>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
