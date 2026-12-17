from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "release_policy.py"
_SPEC = importlib.util.spec_from_file_location("release_policy", SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
release_policy = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release_policy)


def test_no_release_tag_uses_d_zero():
    assert release_policy.next_version("1.1.0", ["v1.0.0", "v1.0.1"]) == "1.1.0.0"


def test_same_base_increments_d():
    assert release_policy.next_version("1.1.0", ["v1.1.0.0"]) == "1.1.0.1"


def test_upstream_base_change_resets_d():
    assert release_policy.next_version("1.2.0", ["v1.1.0.0", "v1.1.0.7"]) == "1.2.0.0"


def test_numeric_d_sorting():
    assert release_policy.next_version("1.1.0.9", ["v1.1.0.9"]) == "1.1.0.10"


@pytest.mark.parametrize("bad", ["1.1.0-beta", "1.1", "1.1.x", "1.1.0.0.0"])
def test_non_numeric_base_is_rejected(bad):
    with pytest.raises(release_policy.VersionError):
        release_policy.next_version(bad, [])


def test_resume_when_head_tag_matches_source():
    assert release_policy.plan_release(
        "1.1.0.0", ["v1.1.0.0"], ["v1.1.0.0"]
    ) == ("1.1.0.0", True)


def test_new_commit_after_release_increments():
    assert release_policy.plan_release(
        "1.1.0.0", ["v1.1.0.0"], []
    ) == ("1.1.0.1", False)


def test_read_write_source_version_roundtrip(tmp_path):
    path = tmp_path / "_version.py"
    path.write_text('"""version"""\n\n__version__ = "1.1.0"\n', encoding="utf-8")
    release_policy.write_source_version("1.1.0.0", path)
    assert release_policy.read_source_version(path) == "1.1.0.0"
    assert path.read_text(encoding="utf-8").endswith('__version__ = "1.1.0.0"\n')
