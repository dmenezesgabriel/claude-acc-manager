"""Backlog ledger parsing, `← next` markers, row size, and staged ship-history findings."""
import json
import tempfile
import unittest
from pathlib import Path

from doc_drift_support import commit_all, run_cli, run_git, write_file
from find_doc_drift import CONFIG_FILE_NAME, Finding, parse_backlog_rows, run_audit

_HEAD = "| ID | Capability | State |\n| --- | --- | --- |\n"


def _audit_backlog(root: Path, rows: str, *, max_row_bytes: int = 2000) -> list[Finding]:
    write_file(root, "docs/backlog.md", "# Backlog\n\n" + _HEAD + rows)
    return run_audit(root, scope="backlog", max_row_bytes=max_row_bytes)


class WhenParsingLedgerRows(unittest.TestCase):
    def test_rows_carry_one_based_line_numbers_and_the_raw_state_cell(self) -> None:
        rows = parse_backlog_rows("intro\n\n" + _HEAD + "| SL-001 | A | **Shipped (v1)** |\n| SL-002 | B | open ← next |\n")
        self.assertEqual(
            [(r.item_id, r.line_number, r.state_cell, r.is_shipped, r.is_next) for r in rows],
            [("SL-001", 5, "**Shipped (v1)**", True, False), ("SL-002", 6, "open ← next", False, True)],
        )

    def test_row_bytes_counts_utf8_bytes_of_the_untrimmed_line(self) -> None:
        (row,) = parse_backlog_rows(_HEAD + "| SL-001 | é | open |\n")
        self.assertEqual(row.row_bytes, len("| SL-001 | é | open |".encode()))

    def test_shipped_detection_ignores_markup_and_case_but_not_other_words(self) -> None:
        states = {"shipped": True, "`shipped`": True, "**SHIPPED**": True, "unshipped": False, "not shipped": False, "open": False}
        for state, expected in states.items():
            with self.subTest(state=state):
                (row,) = parse_backlog_rows(_HEAD + f"| SL-001 | A | {state} |\n")
                self.assertEqual(row.is_shipped, expected)

    def test_short_rows_are_skipped_without_ending_the_table(self) -> None:
        md = "| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | A |\n| SL-002 | B | open |\n"
        self.assertEqual([r.item_id for r in parse_backlog_rows(md)], ["SL-002"])

    def test_row_with_exactly_enough_cells_is_kept(self) -> None:
        self.assertEqual([r.item_id for r in parse_backlog_rows("| ID | State |\n| --- | --- |\n| SL-001 | open |\n")], ["SL-001"])

    def test_columns_may_come_in_either_order_and_use_status_or_state(self) -> None:
        (row,) = parse_backlog_rows("| Status | Note | Slice |\n| --- | --- | --- |\n| shipped | n | SL-007 |\n")
        self.assertEqual((row.item_id, row.is_shipped), ("SL-007", True))

    def test_first_matching_header_cell_wins(self) -> None:
        (row,) = parse_backlog_rows("| ID | # | State | Status |\n| --- | --- | --- | --- |\n| SL-001 | X | open | shipped |\n")
        self.assertEqual((row.item_id, row.is_shipped), ("SL-001", False))

    def test_header_without_both_columns_yields_no_rows(self) -> None:
        self.assertEqual(parse_backlog_rows("| ID | Name |\n| --- | --- |\n| SL-001 | A |\n"), [])
        self.assertEqual(parse_backlog_rows("| Name | State |\n| --- | --- |\n| SL-001 | open |\n"), [])

    def test_table_context_ends_at_a_non_table_line(self) -> None:
        md = _HEAD + "| SL-001 | A | open |\n\n| SL-002 | B | open |\n"
        self.assertEqual([r.item_id for r in parse_backlog_rows(md)], ["SL-001"])

    def test_fenced_tables_are_skipped_and_the_fence_state_resets_after_closing(self) -> None:
        md = "```\n" + _HEAD + "| SL-001 | A | open |\n```\n" + _HEAD + "| SL-002 | B | open |\n"
        self.assertEqual([(r.item_id, r.line_number) for r in parse_backlog_rows(md)], [("SL-002", 8)])

    def test_separator_variants_are_not_rows(self) -> None:
        md = "| ID | Capability | State |\n|:---:|---:|:---|\n| SL-001 | A | open |\n"
        self.assertEqual([r.item_id for r in parse_backlog_rows(md)], ["SL-001"])

    def test_milestone_tables_accept_free_text_labels_but_id_tables_do_not(self) -> None:
        milestone = "| Milestone | State |\n| --- | --- |\n| Phase one | open |\n"
        by_id = "| ID | State |\n| --- | --- |\n| Phase one | open |\n"
        self.assertEqual([r.item_id for r in parse_backlog_rows(milestone)], ["Phase one"])
        self.assertEqual(parse_backlog_rows(by_id), [])

    def test_pipes_escaped_inside_cells_do_not_split_them(self) -> None:
        (row,) = parse_backlog_rows(_HEAD + "| SL-001 | a \\| b | shipped |\n")
        self.assertEqual((row.item_id, row.state_cell), ("SL-001", "shipped"))


class WhenCheckingNextMarkers(unittest.TestCase):
    def test_second_marker_is_the_reported_line_and_all_markers_are_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _audit_backlog(Path(tmp), "| SL-001 | A | open ← next |\n| SL-002 | B | open ← next |\n| SL-003 | C | open ← next |\n")
            (finding,) = findings
            self.assertEqual((finding.path, finding.line, finding.severity, finding.code), ("docs/backlog.md", 6, "error", "backlog.multiple_next"))
            self.assertEqual(finding.message, "Multiple rows carry '← next': SL-001 (L5), SL-002 (L6), SL-003 (L7)")

    def test_shipped_row_still_marked_next_is_an_error_on_its_own_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _audit_backlog(Path(tmp), "| SL-001 | A | open |\n| SL-002 | B | shipped ← next |\n")
            (finding,) = findings
            self.assertEqual((finding.path, finding.line, finding.severity), ("docs/backlog.md", 6, "error"))
            self.assertEqual(finding.message, "SL-002 is shipped but still carries '← next'")

    def test_single_open_marker_is_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_audit_backlog(Path(tmp), "| SL-001 | A | shipped |\n| SL-002 | B | open ← next |\n"), [])


class WhenCheckingRowSize(unittest.TestCase):
    def test_row_at_the_limit_passes_and_one_byte_over_warns_with_exact_numbers(self) -> None:
        row = "| SL-001 | A | open |"
        limit = len(row.encode())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_audit_backlog(Path(tmp), row + "\n", max_row_bytes=limit), [])
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _audit_backlog(Path(tmp), row + "\n", max_row_bytes=limit - 1)
            self.assertEqual((finding.path, finding.line, finding.severity), ("docs/backlog.md", 5, "warning"))
            self.assertEqual(finding.message, f"SL-001 row is {limit} bytes (limit {limit - 1})")

    def test_non_positive_limit_disables_the_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_audit_backlog(Path(tmp), "| SL-001 | A | open |\n", max_row_bytes=0), [])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_audit_backlog(Path(tmp), "| SL-001 | A | open |\n", max_row_bytes=-1), [])


def _stage_ship(root: Path, *, before: str, after: str, prd_in_history: str | None = None) -> None:
    """Commit `before` as HEAD, then stage `after` as the backlog (tracked PRD history optional)."""
    write_file(root, "docs/slices/README.md", "# Slices\n")
    write_file(root, "docs/backlog.md", _HEAD + before)
    if prd_in_history:
        write_file(root, f"docs/slices/{prd_in_history}", "# PRD\n")
    commit_all(root)
    if prd_in_history:
        run_git(root, "rm", "-q", f"docs/slices/{prd_in_history}")
        run_git(root, "commit", "-q", "-m", "ship: delete PRD")
    write_file(root, "docs/backlog.md", _HEAD + after)
    run_git(root, "add", "docs/backlog.md")


class WhenCheckingStagedShipHistory(unittest.TestCase):
    def _staged_findings(self, root: Path) -> list[Finding]:
        return [f for f in run_audit(root, scope="backlog", git_staged=True) if f.code == "backlog.shipped_without_prd_history"]

    def test_newly_shipped_row_without_prd_history_is_an_error_on_its_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| SL-001 | A | open |\n| SL-002 | B | open |\n", after="| SL-001 | A | open |\n| SL-002 | B | shipped |\n")
            (finding,) = self._staged_findings(root)
            self.assertEqual((finding.path, finding.line, finding.severity), ("docs/backlog.md", 4, "error"))
            self.assertEqual(finding.message, "SL-002 marked shipped with no docs/slices/SL-002-*.md in git history")
            self.assertIn("exempt its prefix", finding.fix)

    def test_prd_that_was_committed_and_later_deleted_counts_as_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| SL-002 | B | open |\n", after="| SL-002 | B | shipped |\n", prd_in_history="SL-002-b.md")
            self.assertEqual(self._staged_findings(root), [])

    def test_history_of_a_different_slice_does_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| SL-002 | B | open |\n", after="| SL-002 | B | shipped |\n", prd_in_history="SL-003-c.md")
            self.assertEqual(len(self._staged_findings(root)), 1)

    def test_rows_already_shipped_at_head_are_not_rechecked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| SL-001 | A | shipped |\n| SL-002 | B | open |\n", after="| SL-001 | A | shipped |\n| SL-002 | B | open |\n")
            self.assertEqual(self._staged_findings(root), [])

    def test_only_rows_that_are_shipped_in_the_index_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| SL-001 | A | shipped |\n| SL-002 | B | open |\n", after="| SL-001 | A | open |\n| SL-002 | B | open |\n")
            self.assertEqual(self._staged_findings(root), [])

    def test_exempt_prefixes_come_from_config_and_match_only_at_the_start_followed_by_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows_open = "| X1 | a | open |\n| R1 | b | open |\n| XY1 | c | open |\n| SX1 | d | open |\n"
            rows_done = "| X1 | a | shipped |\n| R1 | b | shipped |\n| XY1 | c | shipped |\n| SX1 | d | shipped |\n"
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": {"exempt_ship_prefixes": ["X"]}}))
            _stage_ship(root, before=rows_open, after=rows_done)
            flagged = sorted(f.message.split()[0] for f in self._staged_findings(root))
            self.assertEqual(flagged, ["R1", "SX1", "XY1"])

    def test_default_exemption_covers_research_ids_with_letter_suffixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_ship(root, before="| R1b1 | a | open |\n", after="| R1b1 | a | shipped |\n")
            self.assertEqual(self._staged_findings(root), [])

    def test_backlog_new_in_the_index_has_no_head_to_compare_against(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/slices/README.md", "# Slices\n")
            commit_all(root)
            write_file(root, "docs/backlog.md", _HEAD + "| SL-002 | B | shipped |\n")
            run_git(root, "add", "docs/backlog.md")
            self.assertEqual(self._staged_findings(root), [])

    def test_shallow_clone_skips_the_history_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            origin, clone = Path(tmp) / "origin", Path(tmp) / "clone"
            origin.mkdir()
            write_file(origin, "docs/slices/README.md", "# Slices\n")
            write_file(origin, "docs/backlog.md", _HEAD + "| SL-002 | B | open |\n")
            commit_all(origin, "first")
            write_file(origin, "notes.txt", "second commit so depth 1 truncates history\n")
            commit_all(origin, "second")
            run_git(Path(tmp), "clone", "-q", "--depth", "1", f"file://{origin}", str(clone))
            write_file(clone, "docs/backlog.md", _HEAD + "| SL-002 | B | shipped |\n")
            run_git(clone, "add", "docs/backlog.md")
            self.assertEqual(self._staged_findings(clone), [])
            self.assertEqual(run_cli(str(clone), "--scope", "backlog", "--git-staged")[:2], (0, ""))

    def test_without_a_prd_dir_nothing_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", _HEAD + "| SL-002 | B | open |\n")
            commit_all(root)
            write_file(root, "docs/backlog.md", _HEAD + "| SL-002 | B | shipped |\n")
            run_git(root, "add", "docs/backlog.md")
            self.assertEqual(self._staged_findings(root), [])


if __name__ == "__main__":
    unittest.main()
