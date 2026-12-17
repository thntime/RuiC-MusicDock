"""把 upstream/main 合进当前分支；只允许版本文件冲突取上游版本。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

VERSION_FILE = "musicdock/_version.py"


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["git", *args], text=True, capture_output=True)
    if check and result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} 失败（{result.returncode}）：{result.stderr.strip()}"
        )
    return result


def merge_upstream() -> int:
    ancestor = git("merge-base", "--is-ancestor", "upstream/main", "HEAD", check=False)
    if ancestor.returncode == 0:
        print("up_to_date")
        return 0
    if ancestor.returncode != 1:
        raise RuntimeError(ancestor.stderr.strip() or "merge-base 失败")

    result = git("merge", "--no-commit", "--no-ff", "upstream/main", check=False)
    if result.returncode == 0:
        print("merged")
        return 0

    conflicts = git("diff", "--name-only", "--diff-filter=U").stdout.splitlines()
    if conflicts == [VERSION_FILE]:
        git("checkout", "--theirs", "--", VERSION_FILE)
        git("add", "--", VERSION_FILE)
        print("merged")
        return 0
    if conflicts:
        git("merge", "--abort")
        print("conflict:" + ",".join(conflicts))
        return 0

    print(result.stdout.strip(), file=sys.stderr)
    print(result.stderr.strip(), file=sys.stderr)
    return result.returncode or 1


def abort_merge() -> int:
    if not Path(".git/MERGE_HEAD").exists():
        return 0
    result = git("merge", "--abort", check=False)
    if result.returncode != 0:
        print(result.stderr.strip(), file=sys.stderr)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["merge"]:
        return merge_upstream()
    if args == ["abort"]:
        return abort_merge()
    print("用法：sync_upstream.py merge | abort", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
