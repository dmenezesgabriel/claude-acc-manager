"""Active slice PRD checks: required sections, placeholders, backlog mapping, and cited reference paths."""
import tempfile
import unittest
from pathlib import Path

from doc_drift_support import write_file
from find_doc_drift import Finding, run_audit

_BASE = "# SL-005\n\n## Outcome\no\n\n## Demo\nd\n\n## Tasks\n- [ ] T1\n"
_RESEARCH = "\n## Who else implements this\nw\n\n## Implementation inventory\ni\n\n## Gap analysis\ng\n"
_BACKLOG = "| ID | Capability | State |\n| --- | --- | --- |\n| SL-005 | Five | open ← next |\n"


def _prd(root: Path, text: str, *, name: str = "SL-005-five.md", research: bool = False) -> list[Finding]:
    write_file(root, "docs/backlog.md", _BACKLOG)
    write_file(root, f"docs/slices/{name}", text)
    if research:
        write_file(root, "research_repos/demo/real.ts", "export const ok = 1;\n")
    return run_audit(root, scope="prd")


def _missing_sections(text: str, *, research: bool = False) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        findings = _prd(Path(tmp), text, research=research)
        if not findings:
            return None
        (finding,) = findings
        expected = ("prd.missing_section", "warning", 1, "docs/slices/SL-005-five.md")
        assert (finding.code, finding.severity, finding.line, finding.path) == expected, finding
        return finding.message.split(": ", 1)[1]


class WhenCheckingPrdSections(unittest.TestCase):
    def test_complete_prd_is_clean(self) -> None:
        self.assertIsNone(_missing_sections(_BASE))

    def test_each_missing_section_is_named_in_order(self) -> None:
        self.assertEqual(_missing_sections("## Demo\n## Tasks\n"), "Outcome")
        self.assertEqual(_missing_sections("## Outcome\n## Tasks\n"), "Demo / Exit gate")
        self.assertEqual(_missing_sections("## Outcome\n## Demo\n"), "Tasks")
        self.assertEqual(_missing_sections("prose only\n"), "Outcome, Demo / Exit gate, Tasks")

    def test_heading_prefix_variants_and_case_are_accepted(self) -> None:
        self.assertIsNone(_missing_sections("## Outcome statement\n### EXIT GATE\n## Tasks and notes\n"))
        self.assertIsNone(_missing_sections("## outcome\n## Demo / Exit gate\n## tasks\n"))

    def test_heading_must_start_with_the_word_and_sit_at_h2_or_h3_outside_fences(self) -> None:
        self.assertEqual(_missing_sections("## Final outcome\n## Demo\n## Tasks\n"), "Outcome")
        self.assertEqual(_missing_sections("# Outcome\n## Demo\n#### Tasks\n"), "Outcome, Tasks")
        self.assertEqual(_missing_sections("```\n## Outcome\n```\n## Demo\n## Tasks\n"), "Outcome")

    def test_research_sections_are_required_only_when_a_research_dir_exists(self) -> None:
        self.assertIsNone(_missing_sections(_BASE, research=False))
        self.assertEqual(
            _missing_sections(_BASE, research=True),
            "Who else implements this, Implementation inventory, Gap analysis",
        )
        self.assertIsNone(_missing_sections(_BASE + _RESEARCH, research=True))

    def test_each_research_section_is_checked_separately(self) -> None:
        self.assertEqual(_missing_sections(_BASE + "## Gap analysis\n", research=True), "Who else implements this, Implementation inventory")
        self.assertEqual(_missing_sections(_BASE + "## Who else implements this?\n", research=True), "Implementation inventory, Gap analysis")
        self.assertEqual(
            _missing_sections(_BASE + "## Who else implements this\n## Gap analysis\n", research=True),
            "Implementation inventory",
        )


class WhenCheckingPrdPlaceholders(unittest.TestCase):
    def _placeholder_lines(self, body: str) -> list[int]:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _prd(Path(tmp), _BASE + body)
            self.assertEqual({(f.code, f.severity) for f in findings}, {("prd.unresolved_placeholder", "warning")} if findings else set())
            return [f.line for f in findings]

    def test_every_template_marker_is_flagged_on_its_own_line(self) -> None:
        markers = ["SL-0NN", "ADR-0000", "TBD", "TKTK", "Closes: GAP-NNN", "Closes:   GAP-NNN", "what???", "<capability name>", "<capability>"]
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertEqual(self._placeholder_lines(f"before {marker} after\n"), [11])

    def test_clean_text_near_miss_markers_and_fences_are_not_flagged(self) -> None:
        body = "TBDX xTBD SL-0NNN GAP-NNN alone Closes GAP-NNN ??  <capabilities>\n```\nTBD\n```\n"
        self.assertEqual(self._placeholder_lines(body), [])

    def test_one_finding_per_offending_line_with_one_based_numbers(self) -> None:
        self.assertEqual(self._placeholder_lines("ok\nTBD and TKTK\nfine\nTBD\n"), [12, 14])

    def test_placeholder_on_the_first_line_is_reported_as_line_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _prd(Path(tmp), "TBD\n" + _BASE)
            self.assertEqual([(f.code, f.line) for f in findings], [("prd.unresolved_placeholder", 1)])


class WhenMappingPrdsToTheBacklog(unittest.TestCase):
    def test_prd_without_a_backlog_row_warns_with_its_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _prd(Path(tmp), _BASE, name="SL-006-other.md")
            self.assertEqual((finding.code, finding.severity, finding.line), ("prd.unmapped_id", "warning", 1))
            self.assertEqual(finding.path, "docs/slices/SL-006-other.md")
            self.assertEqual(finding.message, "Active PRD SL-006 has no matching row in backlog.md")

    def test_id_shapes_with_letter_suffixes_map_to_backlog_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "| # | Work | Status |\n| --- | --- | --- |\n| M1 | x | open |\n| R1b | y | open |\n")
            write_file(root, "docs/slices/M1-init.md", _BASE)
            write_file(root, "docs/slices/R1b-more.md", _BASE)
            write_file(root, "docs/slices/M2-ghost.md", _BASE)
            findings = run_audit(root, scope="prd")
            self.assertEqual([(f.code, f.path) for f in findings], [("prd.unmapped_id", "docs/slices/M2-ghost.md")])

    def test_files_without_an_id_or_with_template_names_are_not_mapped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/slices/notes.md", _BASE)
            for name in ("_template.md", "README.md", "readme.md"):
                write_file(root, f"docs/slices/{name}", "no sections TBD\n")
            self.assertEqual(_prd(root, _BASE), [])

    def test_empty_backlog_disables_the_unmapped_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "# Backlog\n")
            write_file(root, "docs/slices/SL-006-other.md", _BASE)
            self.assertEqual(run_audit(root, scope="prd"), [])

    def test_no_prd_dir_means_no_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", _BACKLOG)
            self.assertEqual(run_audit(root, scope="prd"), [])


class WhenCheckingCitedReferencePaths(unittest.TestCase):
    def _missing(self, body: str, *, research: bool = True) -> list[tuple[int, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _prd(Path(tmp), _BASE + (_RESEARCH if research else "") + body, research=research)
            self.assertEqual({(f.code, f.severity) for f in findings}, {("prd.missing_reference_path", "error")} if findings else set())
            return [(f.line, f.message) for f in findings]

    def test_reports_each_missing_citation_with_line_and_normalised_path(self) -> None:
        missing = self._missing("`research_repos/demo/real.ts` ok\n`research_repos/demo/gone.ts` and `research_repo/demo/also-gone.ts`\n")
        self.assertEqual(
            missing,
            [
                (21, "Cited reference path does not exist on disk: research_repos/demo/gone.ts"),
                (21, "Cited reference path does not exist on disk: research_repo/demo/also-gone.ts"),
            ],
        )

    def test_line_ranges_and_trailing_slashes_are_stripped_before_checking(self) -> None:
        body = "`research_repos/demo/real.ts:7` `research_repos/demo/real.ts~3-9` `research_repos/demo/real.ts:7-12` `research_repos/demo/`\n"
        self.assertEqual(self._missing(body), [])
        self.assertEqual(
            self._missing("`research_repos/demo/gone.ts:42`\n"),
            [(20, "Cited reference path does not exist on disk: research_repos/demo/gone.ts")],
        )

    def test_shallow_wildcard_and_templated_citations_are_ignored(self) -> None:
        body = (
            "`research_repos/demo` `research_repos/demo/*` `research_repos/<n>/x.ts` `research_repos/{a,b}/x.ts` "
            "`research_repos/d/…` `research_repos/d/a...b`\n"
        )
        self.assertEqual(self._missing(body), [])

    def test_non_backticked_and_fenced_citations_are_ignored(self) -> None:
        self.assertEqual(self._missing("see research_repos/demo/gone.ts\n```\n`research_repos/demo/gone.ts`\n```\n"), [])

    def test_citations_are_not_checked_without_a_research_dir(self) -> None:
        self.assertEqual(self._missing("`research_repos/demo/gone.ts`\n", research=False), [])


class WhenFlaggingDanglingShippedPrds(unittest.TestCase):
    def test_only_prds_of_shipped_rows_are_dangling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | A | shipped |\n| SL-002 | B | open |\n")
            write_file(root, "docs/slices/SL-001-a.md", _BASE)
            write_file(root, "docs/slices/SL-002-b.md", _BASE)
            write_file(root, "docs/slices/_template.md", _BASE)
            write_file(root, "docs/slices/README.md", _BASE)
            write_file(root, "docs/slices/SL-001-a.txt", _BASE)
            (finding,) = run_audit(root, scope="backlog")
            self.assertEqual(
                (finding.code, finding.severity, finding.line, finding.path),
                ("backlog.dangling_prd", "error", 1, "docs/slices/SL-001-a.md"),
            )
            self.assertEqual(finding.message, "PRD stays on disk although SL-001 is marked shipped")


if __name__ == "__main__":
    unittest.main()
