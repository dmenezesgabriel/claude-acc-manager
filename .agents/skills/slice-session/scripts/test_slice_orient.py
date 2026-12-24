import contextlib
import io
import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
import unittest
from pathlib import Path
from typing import cast

from slice_orient import (
    CONFIG_FILE_NAME,
    build_adr_index,
    build_orientation,
    discover_layout,
    format_adr_index_markdown,
    main,
    parse_backlog_items,
)


def _write(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _sample_repo(root: Path) -> None:
    _write(
        root,
        "docs/backlog.md",
        "# Backlog\n\n| ID | Capability | State |\n| --- | --- | --- |\n"
        "| SL-001 | Init (ADR-0001) | shipped |\n"
        "| SL-002 | Sidebar collapse (GAP-004, ADR-0002) | **open ← next** |\n",
    )
    _write(
        root,
        "docs/slices/SL-002-sidebar.md",
        "# SL-002 — Sidebar\n\nRefs: ADR-0001, GAP-009.\n\n## Tasks\n"
        "```markdown\n- [ ] fake task in fence\n```\n"
        "- [x] T1 — Model. After this task: model works.\n"
        "- [ ] T2 — UI toggle. After this task: user collapses row.\n"
        "- [ ] T3 — Persist state. After this task: reload keeps collapse.\n",
    )
    _write(
        root,
        "docs/adr/0000-template.md",
        "# ADR-0000 — Template\n",
    )
    _write(
        root,
        "docs/adr/0001-split-by-lifetime.md",
        "# ADR-0001 — Split durable from ephemeral\n\nStatus: accepted\nDate: 2026-01-01\n\n## Context\nx\n",
    )
    _write(
        root,
        "docs/adr/0002-use-sqlite.md",
        "---\nstatus: accepted\ndate: 2026-01-02\n---\n\n# ADR-0002 — Use SQLite\n\n## Context\nx\n",
    )
    _write(root, "docs/architecture.md", "# Architecture\n\n## 1. Intro\n")


class WhenOrientingSession(unittest.TestCase):
    def test_orients_next_item_tasks_and_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _sample_repo(root)
            payload = build_orientation(root)
            next_item = payload["next_item"]
            assert isinstance(next_item, dict)
            self.assertEqual(next_item["id"], "SL-002")
            self.assertEqual(next_item["prd_path"], "docs/slices/SL-002-sidebar.md")
            self.assertEqual(next_item["total_tasks"], 3)
            self.assertEqual(next_item["completed_tasks"], 1)
            self.assertEqual(next_item["next_task"], "T2 — UI toggle. After this task: user collapses row.")
            self.assertEqual(next_item["referenced_adrs"], ["ADR-0001", "ADR-0002"])
            self.assertEqual(next_item["referenced_gaps"], ["GAP-004", "GAP-009"])
            self.assertEqual(payload["warnings"], [])

    def test_reports_git_dirty_multiple_next_and_missing_prd_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "maintainer/backlog.md",
                "| # | Deliverable | Validation | State |\n| --- | --- | --- | --- |\n"
                "| M1 | First | ok | shipped ← next |\n"
                "| M2 | Second | ok | open ← next |\n",
            )
            git_bin = shutil.which("git")
            assert git_bin is not None
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"})
            subprocess.run([git_bin, "-C", str(root), "init", "-q"], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "add", "maintainer/backlog.md"], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "commit", "-q", "-m", "init"], env=env, check=True)  # noqa: S603  # nosec B603
            _write(root, "untracked.txt", "wip\n")

            payload = build_orientation(root, commit_limit=5)
            git_info = payload["git"]
            assert isinstance(git_info, dict)
            self.assertTrue(git_info["is_repo"])
            self.assertTrue(git_info["dirty"])
            recent = cast(list[object], git_info["recent_commits"])
            self.assertEqual(len(recent), 1)
            warnings = cast(list[object], payload["warnings"])
            joined = "\n".join(str(w) for w in warnings)
            self.assertIn("uncommitted", joined)
            self.assertIn("Multiple '← next'", joined)
            self.assertIn("shipped", joined)
            self.assertIn("No PRD file found", joined)

    def test_warns_when_no_next_marker_and_truncates_long_summary(self) -> None:
        long_summary = "x" * 300
        md = (
            f"| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | {long_summary} | open |\n\n"
            "| Milestone | Capability | State |\n| --- | --- | --- |\n| Classes and skills | Seven classes | open |\n\n"
            "| Slice | Capability | State |\n| --- | --- | --- |\n| SL-002 | Vertical slice | open |\n"
        )
        items = parse_backlog_items(md)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[1].item_id, "Classes and skills")
        self.assertEqual(items[2].item_id, "SL-002")
        self.assertTrue(items[0].summary.endswith("..."))
        self.assertLessEqual(len(items[0].summary), 240)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/backlog.md", md)
            payload = build_orientation(root, max_row_bytes=100)
            self.assertIsNone(payload["next_item"])
            warnings = cast(list[object], payload["warnings"])
            self.assertTrue(any("No row carries" in str(w) for w in warnings))
            self.assertTrue(any("exceed 100 bytes" in str(w) for w in warnings))

    def test_row_shorter_than_header_keeps_its_id_with_an_empty_summary(self) -> None:
        # Regression (ADR-0002): rows lacking only the summary cell were dropped, while find-doc-drift kept them.
        md = "| Status | # | Slice |\n| --- | --- | --- |\n| open ← next | SL-001 |\n| shipped | SL-002 | Named |\n"
        items = parse_backlog_items(md)
        self.assertEqual([(i.item_id, i.summary, i.state, i.is_next) for i in items], [
            ("SL-001", "", "open ← next", True),
            ("SL-002", "Named", "shipped", False),
        ])

    def test_config_file_name_is_the_documented_public_contract(self) -> None:
        # Pinned literal: other tests import the constant, so only this one catches a wrong value.
        self.assertEqual(CONFIG_FILE_NAME, ".engineering-kit.json")

    def test_config_overrides_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "custom/bl.md", "| ID | State |\n| --- | --- |\n| SL-1 | open ← next |\n")
            _write(root, CONFIG_FILE_NAME, json.dumps({"docs": {"backlog": "custom/bl.md", "research_dirs": ["refs"]}}))
            (root / "refs").mkdir()
            layout = discover_layout(root)
            self.assertEqual(layout.backlog, root / "custom/bl.md")
            self.assertEqual(layout.research_dirs, (root / "refs",))

            _write(root, CONFIG_FILE_NAME, json.dumps("bad"))
            with self.assertRaises(ValueError):
                discover_layout(root)
            _write(root, CONFIG_FILE_NAME, json.dumps({"docs": []}))
            with self.assertRaises(ValueError):
                discover_layout(root)


class WhenBuildingAdrIndexAndCli(unittest.TestCase):
    def test_builds_adr_index_with_query_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _sample_repo(root)
            all_adrs = build_adr_index(root)
            self.assertEqual([(a.id, a.status, a.date) for a in all_adrs], [
                ("ADR-0001", "accepted", "2026-01-01"),
                ("ADR-0002", "accepted", "2026-01-02"),
            ])
            filtered = build_adr_index(root, query="sqlite")
            self.assertEqual([a.id for a in filtered], ["ADR-0002"])
            md = format_adr_index_markdown(filtered)
            self.assertIn("| ADR-0002 | accepted | 2026-01-02 | Use SQLite |", md)

    def test_cli_modes_and_error_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _sample_repo(root)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main([str(root)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["next_item"]["id"], "SL-002")

            out_json = io.StringIO()
            with contextlib.redirect_stdout(out_json):
                rc_j = main([str(root), "--adr-index", "--format", "json"])
            self.assertEqual(rc_j, 0)
            self.assertEqual(len(json.loads(out_json.getvalue())), 2)

            out_md = io.StringIO()
            with contextlib.redirect_stdout(out_md):
                rc_m = main([str(root), "--adr-index", "--format", "markdown", "--query", "lifetime"])
            self.assertEqual(rc_m, 0)
            self.assertIn("ADR-0001", out_md.getvalue())

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["/nonexistent/path/for/slice-orient"]), 2)

        with tempfile.TemporaryDirectory() as empty_dir:
            err2 = io.StringIO()
            with contextlib.redirect_stderr(err2):
                self.assertEqual(main([empty_dir]), 2)


if __name__ == "__main__":
    unittest.main()
