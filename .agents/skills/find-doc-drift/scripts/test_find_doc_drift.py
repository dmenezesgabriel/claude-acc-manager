import contextlib
import io
import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
import unittest
from pathlib import Path

from find_doc_drift import (
    Finding,
    discover_layout,
    main,
    parse_backlog_rows,
    run_audit,
)


def _write(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _minimal_clean_repo(root: Path, *, layout: str = "docs") -> None:
    base = layout
    _write(
        root,
        f"{base}/backlog.md",
        "# Backlog\n\n| ID | Capability | State |\n| --- | --- | --- |\n"
        "| SL-001 | Shipped thing | shipped |\n"
        "| SL-002 | Next thing | **open ← next** |\n",
    )
    _write(
        root,
        f"{base}/adr/0000-template.md",
        "# ADR-0000 — Template\n\nStatus: proposed\nDate: YYYY-MM-DD\n",
    )
    _write(
        root,
        f"{base}/adr/0001-record-architecture-decisions.md",
        "# ADR-0001 — Split durable from ephemeral\n\nStatus: accepted\nDate: 2026-01-01\n\n"
        "## Context\nNever cite `research_repo/foo/bar.ts`.\n\n## Decision\nSplit.\n\n## Consequences\nClean.\n",
    )
    _write(
        root,
        f"{base}/adr/0002-use-sqlite.md",
        "---\nstatus: accepted\ndate: 2026-01-02\n---\n\n# ADR-0002 — Use SQLite\n\n"
        "## Context and Problem Statement\nLocal store.\n\n## Decision Outcome\nSQLite.\n\n### Consequences\nFast.\n",
    )
    _write(
        root,
        f"{base}/architecture.md",
        "# Architecture\n\n"
        "| Section | Where |\n| --- | --- |\n"
        "| 1–4, 9–11 | this file |\n"
        "| 5 Building blocks | [building-blocks](architecture/building-blocks.md) |\n"
        "| 6 Runtime views | [runtime-views](architecture/runtime-views.md) |\n"
        "| 8 Cross-cutting, 12 Glossary | [cross-cutting](architecture/cross-cutting.md) |\n\n"
        "## 1. Introduction\n## 2. Constraints\n## 3. Context\n## 4. Solution strategy\n"
        "## 9–11. Decisions, quality, risks\n",
    )
    _write(root, f"{base}/architecture/building-blocks.md", "## 5.1 Components\n")
    _write(root, f"{base}/architecture/runtime-views.md", "## 6.1 Flow\n")
    _write(root, f"{base}/architecture/cross-cutting.md", "## 8.1 Logging\n## 12. Glossary\n")
    _write(
        root,
        f"{base}/slices/SL-002-next-thing.md",
        "# SL-002 — Next thing\n\n## Outcome\nWorks.\n\n## Demo\n1. Run.\n\n## Tasks\n- [ ] T1 — Do it.\n",
    )


def _codes(findings: list[Finding]) -> list[str]:
    for finding in findings:
        assert finding.fix.strip(), f"{finding.code} missing actionable fix"
    return [f.code for f in findings]


class WhenDiscoveringLayout(unittest.TestCase):
    def test_auto_discovers_docs_and_maintainer_layouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root, layout="maintainer")
            layout = discover_layout(root)
            self.assertEqual(layout.backlog, root / "maintainer/backlog.md")
            self.assertEqual(layout.adr_dir, root / "maintainer/adr")
            self.assertEqual(layout.prd_dir, root / "maintainer/slices")
            self.assertEqual(layout.architecture, root / "maintainer/architecture.md")
            self.assertEqual(layout.architecture_dir, root / "maintainer/architecture")

    def test_honors_agent_harness_json_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "custom/board.md", "| # | Work | Status |\n| --- | --- | --- |\n| M1 | X | open ← next |\n")
            _write(root, "custom/refs/demo/a.py", "x = 1\n")
            _write(
                root,
                ".agent-harness.json",
                json.dumps({"docs": {"backlog": "custom/board.md", "research_dirs": ["custom/refs"]}}),
            )
            layout = discover_layout(root)
            self.assertEqual(layout.backlog, root / "custom/board.md")
            self.assertEqual(layout.research_dirs, (root / "custom/refs",))

    def test_rejects_malformed_config_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, ".agent-harness.json", json.dumps(["not-an-object"]))
            with self.assertRaises(ValueError):
                discover_layout(root)
            _write(root, ".agent-harness.json", json.dumps({"docs": "not-an-object"}))
            with self.assertRaises(ValueError):
                discover_layout(root)


class WhenCheckingBacklogAndLifecycle(unittest.TestCase):
    def test_parses_varied_table_headers_and_backticked_ids(self) -> None:
        md = (
            "```markdown\n| ID | State |\n| --- | --- |\n| SL-999 | open ← next |\n```\n"
            "| # | Deliverable | Validation | State |\n| --- | --- | --- | --- |\n"
            "| `M1` | Init | ok | shipped |\n"
            "| R1b1 | Research | ok | shipped |\n"
            "| M2 | Next | test | **open ← next** |\n"
            "| not-an-id | Ignore | — | open |\n\n"
            "| Milestone | Capability | State |\n| --- | --- | --- |\n"
            "| Classes and skills | Seven classes | open |\n"
        )
        rows = parse_backlog_rows(md)
        self.assertEqual(
            [(r.item_id, r.is_shipped, r.is_next) for r in rows],
            [("M1", True, False), ("R1b1", True, False), ("M2", False, True), ("Classes and skills", False, False)],
        )

    def test_flags_multiple_next_shipped_next_dangling_prd_and_oversized_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            huge = "x" * 2100
            _write(
                root,
                "docs/backlog.md",
                "| ID | Capability | State |\n| --- | --- | --- |\n"
                "| SL-001 | Done | shipped ← next |\n"
                f"| SL-002 | {huge} | open ← next |\n",
            )
            _write(root, "docs/slices/SL-001-done.md", "# SL-001\n\n## Outcome\nx\n\n## Demo\n1\n\n## Tasks\n- [x] T1\n")
            findings = run_audit(root, scope="backlog", max_row_bytes=2000)
            self.assertEqual(
                set(_codes(findings)),
                {"backlog.multiple_next", "backlog.shipped_marked_next", "backlog.dangling_prd", "backlog.oversized_row"},
            )

    def test_staged_ship_requires_prd_history_except_exempt_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            _write(
                root,
                "docs/backlog.md",
                "| ID | Capability | State |\n| --- | --- | --- |\n"
                "| SL-002 | Next | open ← next |\n"
                "| R1 | Research | open |\n",
            )
            git_bin = shutil.which("git")
            assert git_bin is not None
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"})
            subprocess.run([git_bin, "-C", str(root), "init", "-q"], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "add", "docs/backlog.md"], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "commit", "-q", "-m", "init"], env=env, check=True)  # noqa: S603  # nosec B603

            # Flip both SL-002 (no PRD ever committed) and R1 (exempt research prefix) to shipped.
            _write(
                root,
                "docs/backlog.md",
                "| ID | Capability | State |\n| --- | --- | --- |\n"
                "| SL-002 | Next | shipped |\n"
                "| R1 | Research | shipped |\n",
            )
            subprocess.run([git_bin, "-C", str(root), "add", "docs/backlog.md"], env=env, check=True)  # noqa: S603  # nosec B603
            findings = run_audit(root, scope="backlog", git_staged=True)
            ship_errors = [f for f in findings if f.code == "backlog.shipped_without_prd_history"]
            self.assertEqual(len(ship_errors), 1)
            self.assertIn("SL-002", ship_errors[0].message)


class WhenCheckingMadrAdrs(unittest.TestCase):
    def test_clean_repo_passes_both_madr_styles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            self.assertEqual(run_audit(root, scope="adr"), [])

    def test_flags_adr_defects_and_ignores_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            _write(root, "docs/adr/0002-duplicate.md", "# ADR-0002 — Dup\n\nStatus: bogus\n\n## Context\nOnly context.\n")
            _write(
                root,
                "docs/adr/0003-leaks.md",
                "# ADR-0003 — Leaks\n\nStatus: superseded by ADR-0999\nDate: 2026-01-03\n\n"
                "## Context\nSee `research_repos/foo/src/a.ts` and `research_repos/…`.\n"
                "```\nresearch_repo/ignored/in-fence.ts\n```\n"
                "## Decision\nUse `evidence/run-1/out.log` and `evidence/<step>/`.\n\n## Consequences\nBad.\n",
            )
            _write(root, "docs/adr/unnumbered.md", "# Unnumbered\n\n## Context\nx\n## Decision\ny\n## Consequences\nz\n")
            findings = run_audit(root, scope="adr")
            codes = _codes(findings)
            self.assertIn("adr.duplicate_number", codes)
            self.assertIn("adr.invalid_status", codes)
            self.assertIn("adr.missing_date", codes)
            self.assertIn("adr.missing_core_section", codes)
            self.assertIn("adr.broken_supersedes", codes)
            self.assertIn("adr.bad_filename", codes)
            self.assertIn("adr.missing_status", codes)
            # Exactly two concrete ephemeral leaks (foo/src/a.ts and evidence/run-1/out.log); placeholders & fence skipped.
            leaks = [f for f in findings if f.code == "adr.ephemeral_reference"]
            self.assertEqual(len(leaks), 2)


class WhenCheckingArc42AndPrds(unittest.TestCase):
    def test_flags_missing_arc42_broken_link_missing_sections_and_ephemeral_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/backlog.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | A | open |\n")
            self.assertEqual(_codes(run_audit(root, scope="arc42")), ["arc42.missing_entry"])

            _write(
                root,
                "docs/architecture.md",
                "# Arch\n\nSee [missing](architecture/missing.md) and [web](https://arc42.org).\n\n"
                "## 1. Introduction\nCites `research_repo/ref/app.py`.\n"
                "## Building block view\n## Runtime\n## Deployment\n## Cross-cutting\n## Glossary\n",
            )
            codes = set(_codes(run_audit(root, scope="arc42")))
            self.assertEqual(codes, {"arc42.broken_split_link", "arc42.ephemeral_reference", "arc42.missing_sections"})

    def test_verifies_prd_sections_placeholders_unmapped_id_and_reference_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            _write(root, "research_repos/demo/real.ts", "export const ok = 1;\n")
            _write(
                root,
                "docs/slices/SL-999-draft.md",
                "# SL-999 — Draft\n\nCloses: GAP-NNN\n\n## Outcome\nNo `GAP-NNN` note is ok, but TBD is not.\n\n"
                "Uses `research_repos/demo/real.ts:1` and `research_repos/demo/missing.ts` and `research_repos/demo/*`.\n",
            )
            findings = run_audit(root, scope="prd")
            codes = _codes(findings)
            self.assertIn("prd.unmapped_id", codes)
            self.assertIn("prd.missing_section", codes)
            self.assertEqual(codes.count("prd.missing_reference_path"), 1)
            self.assertEqual(codes.count("prd.unresolved_placeholder"), 2)

    def test_checks_durable_md_links_and_source_code_comments_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            _write(
                root,
                "docs/adr/0003-broken-link.md",
                "# ADR-0003 — Broken link\n\nStatus: accepted\nDate: 2026-01-03\n\n"
                "## Context\nSee [missing](0999-missing.md) and [ok](0001-record-architecture-decisions.md).\n\n"
                "## Decision\nDone.\n\n## Consequences\nNone.\n",
            )
            _write(
                root,
                "src/app.py",
                'OK_STR = "research_repos/ignored/in-string.py"\n'
                "# Real leak: research_repos/demo/foo.py and placeholder evidence/<step>/\n"
                "# Slice leak: docs/slices/SL-002-next-thing.md\n",
            )
            _write(
                root,
                "src/ui.ts",
                'const url = "https://example.com/research_repos/not-a-comment";\n'
                "/* Block leak: evidence/run-42/out.log */\n"
                "// Line leak: research_repo/other/bar.ts\n",
            )
            _write(root, "src/node_modules/pkg/index.js", "// research_repos/ignored/vendor.js\n")

            adr_findings = run_audit(root, scope="adr")
            self.assertEqual(_codes(adr_findings), ["docs.broken_link"])

            code_findings = run_audit(root, scope="code")
            self.assertEqual(_codes(code_findings), ["code.ephemeral_citation"] * 4)
            # Strings and node_modules are ignored; comments in app.py (2) and ui.ts (2) are caught.
            self.assertEqual(
                [(f.path, f.line) for f in code_findings],
                [("src/app.py", 2), ("src/app.py", 3), ("src/ui.ts", 2), ("src/ui.ts", 3)],
            )


class WhenInvokingCli(unittest.TestCase):
    def test_clean_repo_exits_zero_and_errors_filter_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main([str(root)])
            self.assertEqual(rc, 0)
            self.assertEqual(out.getvalue(), "")

            # Introduce a warning-only issue (missing date) and verify --min-severity error exits 0.
            _write(
                root,
                "docs/adr/0003-nodate.md",
                "# ADR-0003 — No date\n\nStatus: accepted\n\n## Context\nx\n## Decision\ny\n## Consequences\nz\n",
            )
            out_warn = io.StringIO()
            with contextlib.redirect_stdout(out_warn):
                rc_warn = main([str(root), "--min-severity", "warning"])
            self.assertEqual(rc_warn, 1)
            self.assertEqual(json.loads(out_warn.getvalue().strip())["code"], "adr.missing_date")

            out_err = io.StringIO()
            with contextlib.redirect_stdout(out_err):
                rc_err = main([str(root), "--min-severity", "error"])
            self.assertEqual(rc_err, 0)
            self.assertEqual(out_err.getvalue(), "")

    def test_rev_audits_committed_snapshot_without_working_tree_race(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _minimal_clean_repo(root)
            _write(root, "AGENTS.md", "# Rules\n")
            _write(
                root,
                "docs/backlog.md",
                "# Backlog\n\nSee [AGENTS](../AGENTS.md).\n\n| ID | Capability | State |\n| --- | --- | --- |\n"
                "| SL-001 | Shipped thing | shipped |\n| SL-002 | Next thing | **open ← next** |\n",
            )
            git_bin = shutil.which("git")
            assert git_bin is not None
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"})
            subprocess.run([git_bin, "-C", str(root), "init", "-q"], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "add", "."], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "commit", "-q", "-m", "clean"], env=env, check=True)  # noqa: S603  # nosec B603

            # Dirty the live working tree with an ADR leak; --rev HEAD must stay clean.
            _write(
                root,
                "docs/adr/0003-dirty-wip.md",
                "# ADR-0003 — WIP\n\nStatus: accepted\nDate: 2026-01-03\n\n"
                "## Context\nSee `research_repos/foo/bar.ts`.\n\n## Decision\nx\n\n## Consequences\ny\n",
            )
            self.assertEqual(run_audit(root, rev="HEAD"), [])

            # Once committed, --rev HEAD --summary reports the leak and trailing summary line.
            subprocess.run([git_bin, "-C", str(root), "add", "."], env=env, check=True)  # noqa: S603  # nosec B603
            subprocess.run([git_bin, "-C", str(root), "commit", "-q", "-m", "leak"], env=env, check=True)  # noqa: S603  # nosec B603
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main([str(root), "--rev", "HEAD", "--min-severity", "error", "--summary"])
            self.assertEqual(rc, 1)
            lines = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertEqual(lines[0]["code"], "adr.ephemeral_reference")
            self.assertEqual(lines[-1], {"summary": True, "errors": 1, "warnings": 0, "rev": "HEAD"})

            # Unknown revision exits 2.
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main([str(root), "--rev", "nonexistent-ref"]), 2)

    def test_bad_path_or_non_framework_repo_exits_two(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc_missing = main(["/nonexistent/path/for/find-doc-drift"])
        self.assertEqual(rc_missing, 2)

        with tempfile.TemporaryDirectory() as tmp:
            err2 = io.StringIO()
            with contextlib.redirect_stderr(err2):
                rc_empty = main([tmp])
            self.assertEqual(rc_empty, 2)


if __name__ == "__main__":
    unittest.main()
