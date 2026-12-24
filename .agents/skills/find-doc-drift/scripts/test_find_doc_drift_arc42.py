"""arc42 section detection, split-file scanning, and link/leak findings, observed through `run_audit`."""
import tempfile
import unittest
from pathlib import Path

from doc_drift_support import finding_codes, write_file
from find_doc_drift import Finding, run_audit

_CORE = frozenset({1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12})


def _arc42(root: Path, entry_text: str) -> list[Finding]:
    write_file(root, "docs/architecture.md", entry_text)
    return run_audit(root, scope="arc42")


def _missing_core(root: Path, entry_text: str) -> set[int]:
    """Core sections reported undetected for `entry_text`; empty when none are reported."""
    findings = [f for f in _arc42(root, entry_text) if f.code == "arc42.missing_sections"]
    if not findings:
        return set()
    listed = findings[0].message.split(": ", 1)[1]
    return {int(token.strip().lstrip("§")) for token in listed.split(",")}


class WhenDetectingArc42SectionsFromHeadings(unittest.TestCase):
    def _assert_covers(self, entry_text: str, covered: set[int]) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_CORE - _missing_core(Path(tmp), entry_text), covered & _CORE, entry_text)

    def test_numbered_headings_cover_their_number(self) -> None:
        cases = {
            "## 1. Introduction": {1},
            "## 2 Constraints": {2},
            "### 3.2 Scope": {3},
            "## 10. Quality": {10},
            "## 11": {11},
            "## 12 Notes": {12},
            "## 12. Glossary": {12},
            "## 4.1.": {4},
        }
        for heading, covered in cases.items():
            with self.subTest(heading=heading):
                self._assert_covers(heading + "\n", covered)

    def test_out_of_range_or_malformed_numbers_cover_nothing(self) -> None:
        for heading in ("## 0. Zero", "## 13. Thirteen", "## 99 Far", "## 123 Three digits", "## 4x Letters", "# 4. Title level"):
            with self.subTest(heading=heading):
                self._assert_covers(heading + "\n", set())

    def test_heading_levels_below_h3_and_fenced_headings_are_ignored(self) -> None:
        self._assert_covers("#### 5. Deep\n", set())
        self._assert_covers("```\n## 5. Fenced\n```\n", set())
        self._assert_covers("```\n## 5. Fenced\n```\n## 6. Real\n", {6})

    def test_ranges_cover_every_section_between_endpoints(self) -> None:
        cases: dict[str, set[int]] = {
            "## 1–4. Basics": {1, 2, 3, 4},
            "## 9-11. Decisions": {9, 10, 11},
            "## 5 – 6 spaced": {5, 6},
            "## 1–12 Everything": set(range(1, 13)),
            "## 12–12 Single": {12},
            "## 4–4 Same": {4},
        }
        for heading, covered in cases.items():
            with self.subTest(heading=heading):
                self._assert_covers(heading + "\n", covered)

    def test_invalid_ranges_cover_nothing(self) -> None:
        for heading in ("## 0–3 From zero", "## 9–13 Past twelve", "## 6–2 Backwards", "## 12–20 Above"):
            with self.subTest(heading=heading):
                self._assert_covers(heading + "\n", set())

    def test_keywords_cover_their_section_case_insensitively(self) -> None:
        cases: dict[str, set[int]] = {
            "## Building block view": {5},
            "## RUNTIME view": {6},
            "## Cross-cutting concepts": {8},
            "## Crosscutting concepts": {8},
            "## Glossary": {12},
            "## Deployment view": set(),
        }
        for heading, covered in cases.items():
            with self.subTest(heading=heading):
                self._assert_covers(heading + "\n", covered)

    def test_number_and_keyword_on_one_heading_both_count(self) -> None:
        self._assert_covers("## 5. Building block view\n## 8 Cross-cutting\n", {5, 8})


class WhenDetectingArc42SectionsFromTables(unittest.TestCase):
    def _assert_covers(self, entry_text: str, covered: set[int]) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_CORE - _missing_core(Path(tmp), entry_text), covered, entry_text)

    def test_first_cell_numbers_and_ranges_count(self) -> None:
        self._assert_covers("| 1–4, 9–11 | this file |\n", {1, 2, 3, 4, 9, 10, 11})
        self._assert_covers("| 8 Cross-cutting, 12 Glossary | x |\n", {8, 12})
        self._assert_covers("| 5 Building blocks | x |\n", {5})

    def test_only_the_first_cell_is_read(self) -> None:
        self._assert_covers("| Section | 5 |\n", set())
        self._assert_covers("| Topic | 1–12 |\n", set())

    def test_out_of_range_tokens_are_dropped_in_table_rows(self) -> None:
        self._assert_covers("| 13 | x |\n| 0 | y |\n| 9–13 | z |\n", {9})

    def test_fenced_tables_and_non_table_text_are_ignored(self) -> None:
        self._assert_covers("```\n| 5 | x |\n```\nPlain 6 text\n", set())

    def test_row_without_cells_contributes_nothing(self) -> None:
        self._assert_covers("|\n", set())


class WhenScanningSplitArc42Files(unittest.TestCase):
    def _split_repo(self, root: Path) -> None:
        write_file(root, "docs/architecture.md", "# Arch\n\n## 1–4. Basics\n")
        write_file(root, "docs/architecture/blocks.md", "## 5. Building blocks\n## 6. Runtime\n")
        write_file(root, "docs/architecture/rest.md", "## 8. Cross-cutting\n## 9–11. Rest\n## 12. Glossary\n")

    def test_sections_in_split_files_count_toward_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._split_repo(root)
            self.assertEqual(run_audit(root, scope="arc42"), [])

    def test_only_markdown_files_in_the_split_dir_are_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._split_repo(root)
            write_file(root, "docs/architecture/rest.md", "")
            write_file(root, "docs/architecture/rest.txt", "## 8. Cross-cutting\n## 9–11. Rest\n## 12. Glossary\n")
            self.assertEqual(_missing_core(root, "# Arch\n\n## 1–4. Basics\n"), {8, 9, 10, 11, 12})

    def test_missing_sections_finding_is_a_warning_on_the_entry_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _arc42(Path(tmp), "## 1–11. All but the last\n")
            self.assertEqual(
                [(f.path, f.line, f.severity, f.code) for f in findings],
                [("docs/architecture.md", 1, "warning", "arc42.missing_sections")],
            )
            self.assertEqual(findings[0].message, "arc42 core section(s) not detected across architecture docs: §12")

    def test_missing_sections_are_listed_in_ascending_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            message = _arc42(Path(tmp), "## 9. Nine\n## 3. Three\n")[0].message
            self.assertTrue(message.endswith("§1, §2, §4, §5, §6, §8, §10, §11, §12"), message)

    def test_ephemeral_citation_in_a_split_file_is_reported_against_that_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._split_repo(root)
            write_file(root, "docs/architecture/blocks.md", "## 5. Blocks\n## 6. Runtime\nSee `research_repo/ref/app.py`.\n")
            findings = run_audit(root, scope="arc42")
            self.assertEqual(
                [(f.code, f.path, f.line, f.severity) for f in findings],
                [("arc42.ephemeral_reference", "docs/architecture/blocks.md", 3, "error")],
            )
            self.assertIn("'research_repo/ref/app.py'", findings[0].message)

    def test_split_dir_is_ignored_when_architecture_entry_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/architecture/blocks.md", "## 5. Blocks\n")
            write_file(root, "docs/backlog.md", "# Backlog\n")
            findings = run_audit(root, scope="arc42")
            self.assertEqual(
                [(f.code, f.path, f.line, f.severity) for f in findings],
                [("arc42.missing_entry", "docs/architecture.md", 1, "warning")],
            )


class WhenCheckingArc42Links(unittest.TestCase):
    def test_entry_links_to_missing_files_of_any_type_are_errors_with_line_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            findings = _arc42(root, "# Arch\n\n[a](architecture/gone.md) and [b](diagram.png)\n")
            broken = [f for f in findings if f.code == "arc42.broken_split_link"]
            self.assertEqual([(f.line, f.severity, f.path) for f in broken], [(3, "error", "docs/architecture.md")] * 2)
            self.assertEqual([f.message for f in broken], ["Broken link target 'architecture/gone.md'", "Broken link target 'diagram.png'"])

    def test_entry_links_that_resolve_or_are_not_files_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/other.md", "x\n")
            text = (
                "[ok](other.md#frag) [anchor](#top) [web](https://a.b) [plain](http://a.b) [mail](mailto:a@b.c) "
                "[ph](<x>.md) [star](*.md) [dots](a...b.md)\n```\n[fenced](missing.md)\n```\n"
            )
            self.assertEqual([f for f in _arc42(root, text) if f.code == "arc42.broken_split_link"], [])

    def test_split_file_links_use_the_markdown_only_docs_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/architecture/blocks.md", "[a](gone.md) [b](gone.png) [c](#x)\n")
            findings = _arc42(root, "# Arch\n")
            broken = [f for f in findings if f.code != "arc42.missing_sections"]
            self.assertEqual(finding_codes(broken), ["docs.broken_link"])
            self.assertEqual((broken[0].path, broken[0].line, broken[0].severity), ("docs/architecture/blocks.md", 1, "error"))

    def test_entry_link_findings_are_not_duplicated_by_the_split_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _arc42(Path(tmp), "[a](gone.md)\n")
            self.assertEqual(finding_codes([f for f in findings if "link" in f.code]), ["arc42.broken_split_link"])


class WhenConfiguredArchitecturePathIsMissing(unittest.TestCase):
    def test_reports_missing_entry_with_actionable_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | A | open |\n")
            (finding,) = run_audit(root, scope="arc42")
            self.assertEqual(
                (finding.path, finding.line, finding.severity, finding.code),
                ("docs/architecture.md", 1, "warning", "arc42.missing_entry"),
            )
            self.assertEqual(finding.message, "No arc42 architecture.md found under docs/ or maintainer/")
            self.assertIn("maintainer/architecture.md", finding.fix)


if __name__ == "__main__":
    unittest.main()
