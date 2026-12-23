"""Tests for `scripts/sync_eval_counts.py`.

`self-improve.yml` adds cases to `evals/evals.json`; the three documents that
state the count must move with them. Issue #132: case 67 was synthesised while
`PRODUCT.md`, `README.md` and `SKILL.md` still said 66, so `pytest` failed on
the product-contract sensor and the gate refused its own branch.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.check_product_contract import EVAL_COUNT_CLAIM

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "sync_eval_counts.py"


def _documents(stated: int) -> dict[str, str]:
    """The three documents with every stated count set to `stated`."""
    return {
        "PRODUCT.md": (
            "- `evals/evals.json` — "
            f"{stated} eval cases the contract must satisfy; the count is\n"
            "  checked against the file itself.\n"
        ),
        "README.md": (
            "evals/\n"
            "  └── evals.json                      "
            f"{stated} standard-schema eval cases (driving the rubric)\n"
            "- Schema-conformant `evals/evals.json` "
            f"({stated} standard-shape cases passable by any external evaluator).\n"
            "- [ ] Contains at least 3 realistic eval cases in `evals/evals.json` "
            f"(currently {stated})\n"
        ),
        "SKILL.md": (
            "- `evals/evals.json` — "
            f"{stated} eval cases (driving the `skill-evaluator` rubric; see `README.md`)\n"
        ),
    }


def _root(tmp_path: Path, *, count: int, stated: int) -> Path:
    (tmp_path / "evals").mkdir(parents=True, exist_ok=True)
    (tmp_path / "evals" / "evals.json").write_text(
        json.dumps({"evals": [{"id": index} for index in range(1, count + 1)]}),
        encoding="utf-8",
    )
    for name, text in _documents(stated).items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True
    )


class TestSync:
    def test_it_rewrites_every_stated_count(self, tmp_path):
        root = _root(tmp_path, count=67, stated=66)
        result = _run("--root", str(root))
        assert result.returncode == 0, result.stderr
        assert "67 eval case(s)" in result.stdout

        expected = _documents(67)
        for name, text in expected.items():
            assert (root / name).read_text(encoding="utf-8") == text
        product = (root / "PRODUCT.md").read_text(encoding="utf-8")
        assert EVAL_COUNT_CLAIM.findall(product) == ["67"]

    def test_second_run_is_a_no_op(self, tmp_path):
        root = _root(tmp_path, count=67, stated=66)
        first = _run("--root", str(root))
        assert first.returncode == 0, first.stderr
        after_first = {
            name: (root / name).read_text(encoding="utf-8")
            for name in _documents(67)
        }
        second = _run("--root", str(root))
        assert second.returncode == 0, second.stderr
        assert {
            name: (root / name).read_text(encoding="utf-8")
            for name in after_first
        } == after_first

    def test_check_reports_drift_without_writing(self, tmp_path):
        root = _root(tmp_path, count=67, stated=66)
        before = {
            name: (root / name).read_text(encoding="utf-8")
            for name in _documents(66)
        }
        result = _run("--root", str(root), "--check")
        assert result.returncode == 1
        for name in ("PRODUCT.md", "README.md", "SKILL.md"):
            assert name in result.stderr
        assert "67" in result.stderr
        for name, text in before.items():
            assert (root / name).read_text(encoding="utf-8") == text

    def test_check_passes_on_a_synced_root(self, tmp_path):
        root = _root(tmp_path, count=67, stated=66)
        assert _run("--root", str(root)).returncode == 0
        result = _run("--root", str(root), "--check")
        assert result.returncode == 0, result.stderr
        assert "67 eval case(s)" in result.stdout

    def test_a_reworded_phrase_fails_loudly_and_writes_nothing(self, tmp_path):
        root = _root(tmp_path, count=67, stated=66)
        readme = root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8").replace(
                "standard-shape cases", "standard-shape examples"
            ),
            encoding="utf-8",
        )
        result = _run("--root", str(root))
        assert result.returncode == 1
        assert "README.md" in result.stderr
        # All-or-nothing: the other documents must not be half-updated.
        assert (root / "PRODUCT.md").read_text(
            encoding="utf-8"
        ) == _documents(66)["PRODUCT.md"]

    def test_unreadable_evals_is_a_usage_error(self, tmp_path):
        root = _root(tmp_path, count=1, stated=1)
        (root / "evals" / "evals.json").write_text("{not json", encoding="utf-8")
        result = _run("--root", str(root))
        assert result.returncode == 2

    def test_the_real_repository_is_in_sync(self):
        """Runs on every change: a case added without its count update fails
        here instead of only inside the self-improve gate."""
        result = _run("--root", str(REPO_ROOT), "--check")
        assert result.returncode == 0, result.stderr
