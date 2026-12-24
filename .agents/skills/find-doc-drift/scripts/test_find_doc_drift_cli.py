"""Command-line contract of `main`: defaults, option effects, summary line, and exit codes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from doc_drift_support import commit_all, minimal_clean_repo, run_cli, run_git, write_file
from find_doc_drift import Finding

_WARN_ONLY_ADR = "# ADR-0003\n\nStatus: accepted\n\n## Context\nx\n## Decision\ny\n## Consequences\nz\n"
_ERROR_ADR = "# ADR-0004\n\nStatus: accepted\nDate: 2026-01-04\n\n## Context\n`research_repos/foo/bar.ts`\n## Decision\ny\n## Consequences\nz\n"


class _RecordingAudit:
    """Stands in for `run_audit` so a test can see which root `main` chose without touching process cwd."""

    def __init__(self) -> None:
        self.roots: list[Path] = []

    def __call__(self, root: Path, **_options: object) -> list[Finding]:
        self.roots.append(root)
        return []


def _repo_with(tmp: str, **adrs: str) -> Path:
    root = Path(tmp)
    minimal_clean_repo(root)
    for name, text in adrs.items():
        write_file(root, f"docs/adr/{name}.md", text)
    return root


class WhenPassingScopeAndSeverity(unittest.TestCase):
    def test_defaults_audit_everything_and_report_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0003-nodate": _WARN_ONLY_ADR})
            rc, out, err = run_cli(str(root))
            self.assertEqual((rc, err), (1, ""))
            self.assertEqual([json.loads(line)["code"] for line in out.splitlines()], ["adr.missing_date"])

    def test_scope_restricts_which_checks_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0003-nodate": _WARN_ONLY_ADR})
            for scope in ("backlog", "arc42", "prd", "code"):
                with self.subTest(scope=scope):
                    self.assertEqual(run_cli(str(root), "--scope", scope)[:2], (0, ""))
            rc, out, _ = run_cli(str(root), "--scope", "adr")
            self.assertEqual((rc, json.loads(out)["code"]), (1, "adr.missing_date"))

    def test_unknown_scope_or_severity_is_rejected_by_the_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp)
            for bad in (("--scope", "everything"), ("--min-severity", "info")):
                with self.subTest(bad=bad), self.assertRaises(SystemExit) as raised:
                    run_cli(str(root), *bad)
                self.assertEqual(raised.exception.code, 2)

    def test_each_finding_is_one_json_object_per_line_with_every_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0004-leak": _ERROR_ADR})
            _, out, _ = run_cli(str(root), "--min-severity", "error")
            (record,) = [json.loads(line) for line in out.splitlines()]
            self.assertEqual(set(record), {"path", "line", "severity", "code", "message", "fix"})
            self.assertEqual((record["path"], record["line"], record["severity"]), ("docs/adr/0004-leak.md", 7, "error"))

    def test_error_floor_hides_warnings_and_exits_zero_when_only_warnings_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0003-nodate": _WARN_ONLY_ADR})
            self.assertEqual(run_cli(str(root), "--min-severity", "error")[:2], (0, ""))

    def test_error_floor_still_reports_errors_alongside_hidden_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0003-nodate": _WARN_ONLY_ADR, "0004-leak": _ERROR_ADR})
            rc, out, _ = run_cli(str(root), "--min-severity", "error")
            self.assertEqual((rc, [json.loads(line)["severity"] for line in out.splitlines()]), (1, ["error"]))


class WhenPassingRootArgument(unittest.TestCase):
    def test_root_defaults_to_the_current_directory(self) -> None:
        audit = _RecordingAudit()
        with mock.patch("find_doc_drift.run_audit", audit):
            rc, out, err = run_cli("--min-severity", "error")
        self.assertEqual((rc, out, err, audit.roots), (0, "", "", [Path.cwd().resolve()]))

    def test_file_as_root_exits_two_naming_the_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = write_file(Path(tmp), "file.txt", "x")
            rc, out, err = run_cli(str(target))
            self.assertEqual((rc, out), (2, ""))
            self.assertIn(f"error: {target.resolve()} is not a directory", err)

    def test_directory_without_framework_files_exits_two_naming_the_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, err = run_cli(tmp)
            self.assertEqual((rc, out), (2, ""))
            self.assertIn(f"error: {Path(tmp).resolve()}: no backlog.md, adr/, slices/prd/, architecture.md, or code dirs found", err)


class WhenPassingBacklogOptions(unittest.TestCase):
    def _fat_row_repo(self, tmp: str, note_bytes: int) -> Path:
        root = _repo_with(tmp)
        write_file(
            root,
            "docs/backlog.md",
            "| ID | Capability | State |\n| --- | --- | --- |\n"
            f"| SL-001 | {'x' * note_bytes} | shipped |\n| SL-002 | Next | **open ← next** |\n",
        )
        return root

    def test_default_row_limit_is_two_thousand_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_cli(self._fat_row_repo(tmp, 1900).as_posix(), "--scope", "backlog")[:2], (0, ""))
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _ = run_cli(self._fat_row_repo(tmp, 2100).as_posix(), "--scope", "backlog")
            record = json.loads(out)
            self.assertEqual((rc, record["code"], record["severity"]), (1, "backlog.oversized_row", "warning"))
            self.assertIn("(limit 2000)", record["message"])

    def test_max_row_bytes_overrides_the_limit_and_zero_disables_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._fat_row_repo(tmp, 300)
            rc, out, _ = run_cli(str(root), "--scope", "backlog", "--max-row-bytes", "200")
            self.assertEqual((rc, json.loads(out.splitlines()[0])["message"].endswith("(limit 200)")), (1, True))
            self.assertEqual(run_cli(str(root), "--scope", "backlog", "--max-row-bytes", "0")[:2], (0, ""))
            self.assertEqual(run_cli(str(root), "--scope", "backlog", "--max-row-bytes", "-5")[:2], (0, ""))

    def test_git_staged_flag_enables_the_ship_history_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-002 | Next | open ← next |\n")
            write_file(root, "docs/slices/README.md", "# Slices\n")
            commit_all(root)
            write_file(root, "docs/backlog.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-002 | Next | shipped |\n")
            run_git(root, "add", "docs/backlog.md")
            self.assertEqual(run_cli(str(root), "--scope", "backlog")[:2], (0, ""))
            rc, out, _ = run_cli(str(root), "--scope", "backlog", "--git-staged")
            record = json.loads(out)
            self.assertEqual((rc, record["code"], record["severity"]), (1, "backlog.shipped_without_prd_history", "error"))


class WhenAskingForSummary(unittest.TestCase):
    def test_summary_counts_findings_at_or_above_the_floor_and_omits_rev_on_live_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0003-nodate": _WARN_ONLY_ADR, "0004-leak": _ERROR_ADR})
            _, out, _ = run_cli(str(root), "--summary")
            lines = [json.loads(line) for line in out.splitlines()]
            self.assertEqual(lines[-1], {"summary": True, "errors": 1, "warnings": 1})
            self.assertEqual(len(lines), 3)
            _, out_err, _ = run_cli(str(root), "--summary", "--min-severity", "error")
            self.assertEqual([json.loads(line) for line in out_err.splitlines()][-1], {"summary": True, "errors": 1, "warnings": 0})

    def test_summary_is_silent_when_nothing_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp)
            self.assertEqual(run_cli(str(root), "--summary")[:2], (0, ""))

    def test_without_the_flag_no_summary_line_is_printed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo_with(tmp, **{"0004-leak": _ERROR_ADR})
            _, out, _ = run_cli(str(root))
            self.assertTrue(all("summary" not in json.loads(line) for line in out.splitlines()))


if __name__ == "__main__":
    unittest.main()
