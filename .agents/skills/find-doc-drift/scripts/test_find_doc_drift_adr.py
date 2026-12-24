"""ADR status, metadata, section, filename, and leak findings, observed through `run_audit(scope="adr")`."""
import tempfile
import unittest
from pathlib import Path

from doc_drift_support import write_file
from find_doc_drift import Finding, run_audit

_BODY = "## Context\nc\n\n## Decision\nd\n\n## Consequences\ne\n"


def _adr(root: Path, text: str, name: str = "0002-x.md", *, extra: dict[str, str] | None = None) -> list[Finding]:
    write_file(root, "docs/adr/0001-first.md", f"Status: accepted\nDate: 2026-01-01\n\n{_BODY}")
    write_file(root, f"docs/adr/{name}", text)
    for other, content in (extra or {}).items():
        write_file(root, f"docs/adr/{other}", content)
    return [f for f in run_audit(root, scope="adr") if f.path.endswith(name)]


def _status(root: Path, status_line: str) -> list[Finding]:
    return _adr(root, f"{status_line}\nDate: 2026-01-02\n\n{_BODY}")


class WhenReadingAdrStatus(unittest.TestCase):
    def test_valid_status_tokens_in_any_case_and_with_trailing_text_pass(self) -> None:
        lines = [
            "Status: accepted", "Status: Accepted", "Status: PROPOSED", "status: deprecated", "Status: rejected",
            "Status: accepted (2026-01-05)", "Status: accepted; revisit in Q3", "Status: accepted, pending review",
            "Status: accepted. Reviewed", "Status: accepted: final", "Status: accepted\tlater",
            "Status:accepted", "- Status: accepted", "* **Status:** accepted",
        ]
        for line in lines:
            with self.subTest(line=line), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(_status(Path(tmp), line), [])

    def test_unrecognised_status_is_a_warning_quoting_the_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _status(Path(tmp), "Status: bogus thing")
            self.assertEqual((finding.code, finding.severity, finding.line), ("adr.invalid_status", "warning", 1))
            self.assertEqual(finding.message, "Unrecognized MADR status 'bogus thing'")
            self.assertEqual(finding.path, "docs/adr/0002-x.md")

    def test_superseded_by_existing_adr_is_clean_and_by_missing_adr_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_status(Path(tmp), "Status: superseded by ADR-0001"), [])
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _status(Path(tmp), "Status: Superseded   by ADR-0077")
            self.assertEqual((finding.code, finding.severity, finding.line), ("adr.broken_supersedes", "error", 1))
            self.assertEqual(finding.message, "Status cites non-existent ADR-0077")

    def test_supersession_target_is_checked_against_files_not_the_adr_itself(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_status(Path(tmp), "Status: superseded by ADR-0002"), [])

    def test_status_that_is_both_unknown_and_superseding_reports_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            codes = [f.code for f in _status(Path(tmp), "Status: replaced by ADR-0099 superseded by ADR-0098")]
            self.assertEqual(codes, ["adr.invalid_status", "adr.broken_supersedes"])

    def test_missing_or_empty_status_is_an_error(self) -> None:
        for text in ("Date: 2026-01-02\n\n" + _BODY, "Status:\nDate: 2026-01-02\n\n" + _BODY, "## Context\nStatus: accepted\n"):
            with self.subTest(text=text[:20]), tempfile.TemporaryDirectory() as tmp:
                findings = _adr(Path(tmp), text)
                missing = [f for f in findings if f.code == "adr.missing_status"]
                self.assertEqual([(f.severity, f.line) for f in missing], [("error", 1)])

    def test_missing_status_stops_other_status_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            codes = [f.code for f in _adr(Path(tmp), "Date: 2026-01-02\n\n" + _BODY)]
            self.assertEqual(codes, ["adr.missing_status"])


class WhenReadingAdrMetadata(unittest.TestCase):
    def test_frontmatter_values_are_unquoted_and_keys_case_insensitive(self) -> None:
        text = "---\nStatus: 'accepted'\nDATE: \"2026-01-02\"\n---\n\n# T\n\n" + _BODY
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_adr(Path(tmp), text), [])

    def test_frontmatter_without_date_warns_even_if_a_later_body_line_has_one(self) -> None:
        text = "---\nstatus: accepted\n---\n\nDate: 2026-01-02\n\n" + _BODY
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _adr(Path(tmp), text)
            self.assertEqual((finding.code, finding.severity, finding.line), ("adr.missing_date", "warning", 1))

    def test_frontmatter_status_after_the_closing_fence_is_ignored(self) -> None:
        text = "---\ndate: 2026-01-02\n---\n\nstatus: accepted\n\n" + _BODY
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([f.code for f in _adr(Path(tmp), text)], ["adr.missing_status"])

    def test_unrelated_frontmatter_keys_are_not_mistaken_for_status_or_date(self) -> None:
        text = "---\nstatuses: accepted\nupdated: 2026-01-02\nnote without colon\n---\n\n" + _BODY
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([f.code for f in _adr(Path(tmp), text)], ["adr.missing_status", "adr.missing_date"])

    def test_header_metadata_first_occurrence_wins_and_stops_at_first_h2(self) -> None:
        first_wins = "Status: accepted\nStatus: bogus\nDate: 2026-01-02\n\n" + _BODY
        after_h2 = "Status: accepted\n\n## Context\nDate: 2026-01-02\n\n## Decision\nd\n## Consequences\ne\n"
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_adr(Path(tmp), first_wins), [])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([f.code for f in _adr(Path(tmp), after_h2)], ["adr.missing_date"])

    def test_header_colon_in_value_is_kept_whole(self) -> None:
        text = "Status: superseded by ADR-0001: see there\nDate: 2026-01-02\n\n" + _BODY
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_adr(Path(tmp), text), [])


class WhenCheckingAdrSections(unittest.TestCase):
    def _missing(self, body: str) -> str | None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _adr(Path(tmp), f"Status: accepted\nDate: 2026-01-02\n\n{body}")
            if not findings:
                return None
            (finding,) = findings
            self.assertEqual((finding.code, finding.severity, finding.line), ("adr.missing_core_section", "warning", 1))
            return finding.message.split(": ", 1)[1]

    def test_madr_heading_variants_satisfy_each_section(self) -> None:
        bodies = [
            "## Context and Problem Statement\n\n## Decision Outcome\n\n### Consequences\n",
            "## context\n## DECISION\n## Positive Consequences\n",
            "### Context\n### Decision\n### Consequences\n",
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertIsNone(self._missing(body))

    def test_each_missing_section_is_named_in_order(self) -> None:
        self.assertEqual(self._missing("## Decision\n## Consequences\n"), "Context")
        self.assertEqual(self._missing("## Context\n## Consequences\n"), "Decision")
        self.assertEqual(self._missing("## Context\n## Decision\n"), "Consequences")
        self.assertEqual(self._missing("Only prose\n"), "Context, Decision, Consequences")

    def test_decision_drivers_alone_is_not_a_decision(self) -> None:
        self.assertEqual(self._missing("## Context\n## Decision Drivers\n## Consequences\n"), "Decision")
        self.assertIsNone(self._missing("## Context\n## Decision Drivers\n## Decision Outcome\n## Consequences\n"))

    def test_headings_must_be_h2_or_h3_and_outside_fences(self) -> None:
        self.assertEqual(self._missing("# Context\n#### Decision\n## Consequences\n"), "Context, Decision")
        self.assertEqual(self._missing("```\n## Context\n```\n## Decision\n## Consequences\n"), "Context")

    def test_heading_must_start_with_the_word_not_merely_contain_it(self) -> None:
        self.assertEqual(self._missing("## Background context\n## Final decision\n## Consequences\n"), "Context, Decision")


class WhenSelectingAdrFiles(unittest.TestCase):
    def test_template_readme_and_index_are_skipped_in_any_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("0000-template.md", "0000-TEMPLATE.md", "README.md", "readme.md", "Index.md"):
                write_file(root, f"docs/adr/{name}", "no metadata at all\n")
            self.assertEqual(_adr(root, f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}"), [])
            self.assertEqual(run_audit(root, scope="adr"), [])

    def test_non_markdown_files_are_not_adrs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/adr/0009-notes.txt", "x\n")
            self.assertEqual(_adr(root, f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}"), [])
            self.assertEqual(run_audit(root, scope="adr"), [])

    def test_unnumbered_file_warns_about_its_name_and_is_still_content_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            findings = _adr(Path(tmp), "# T\n", name="unnumbered.md")
            self.assertEqual(
                [(f.code, f.severity) for f in findings],
                [
                    ("adr.bad_filename", "warning"),
                    ("adr.missing_status", "error"),
                    ("adr.missing_date", "warning"),
                    ("adr.missing_core_section", "warning"),
                ],
            )
            self.assertEqual(findings[0].message, "ADR filename does not match NNNN-slug.md")

    def test_three_and_five_digit_prefixes_are_bad_filenames(self) -> None:
        for name in ("002-x.md", "00002-x.md", "0002.md"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                findings = _adr(Path(tmp), f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}", name=name)
                self.assertEqual([f.code for f in findings], ["adr.bad_filename"])

    def test_duplicate_number_is_an_error_on_the_second_file_naming_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            good = f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}"
            root = Path(tmp)
            write_file(root, "docs/adr/0002-a.md", good)
            write_file(root, "docs/adr/0002-b.md", good)
            write_file(root, "docs/adr/0001-first.md", good)
            (finding,) = run_audit(root, scope="adr")
            self.assertEqual((finding.code, finding.severity, finding.path, finding.line), ("adr.duplicate_number", "error", "docs/adr/0002-b.md", 1))
            self.assertEqual(finding.message, "Duplicate ADR number 0002: 0002-a.md, 0002-b.md")

    def test_no_adr_dir_means_no_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "docs/backlog.md", "# Backlog\n")
            self.assertEqual(run_audit(root, scope="adr"), [])


class WhenScanningAdrsForEphemeralCitations(unittest.TestCase):
    def _leaks(self, body: str, name: str = "0002-x.md") -> list[tuple[int, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            text = f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}\n{body}"
            findings = [f for f in _adr(Path(tmp), text, name=name) if f.code == "adr.ephemeral_reference"]
            return [(f.line, f.message) for f in findings]

    def test_reports_line_and_quoted_path_for_each_concrete_citation(self) -> None:
        leaks = self._leaks("see research_repos/foo/a.ts and evidence/run-1/out.log")
        self.assertEqual(
            leaks,
            [
                (13, "Durable doc cites ephemeral path 'research_repos/foo/a.ts'"),
                (13, "Durable doc cites ephemeral path 'evidence/run-1'"),
            ],
        )

    def test_singular_research_repo_prefix_is_also_ephemeral(self) -> None:
        self.assertEqual(len(self._leaks("research_repo/foo/a.ts")), 1)

    def test_placeholders_and_longer_identifiers_are_not_citations(self) -> None:
        body = (
            "research_repos/<name>/a evidence/<step>/ research_repos/* research_repos/… research_repos/a.../b "
            "myevidence/run1 my-evidence/run1 x.evidence/run1"
        )
        self.assertEqual(self._leaks(body), [])

    def test_fenced_blocks_are_skipped(self) -> None:
        self.assertEqual(self._leaks("```\nresearch_repos/foo/a.ts\n```"), [])

    def test_evidence_needs_an_alphanumeric_first_character(self) -> None:
        self.assertEqual(self._leaks("evidence/-flag evidence/ evidence/_x"), [])

    def test_adr_0001_is_exempt_but_later_adrs_are_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            leak = f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}\nresearch_repos/foo/a.ts\n"
            write_file(root, "docs/adr/0001-first.md", leak)
            write_file(root, "docs/adr/0010-later.md", leak)
            findings = run_audit(root, scope="adr")
            self.assertEqual([(f.code, f.path) for f in findings], [("adr.ephemeral_reference", "docs/adr/0010-later.md")])


class WhenCheckingAdrLinks(unittest.TestCase):
    def test_broken_markdown_links_are_errors_with_line_and_target(self) -> None:
        text = f"Status: accepted\nDate: 2026-01-02\n\n{_BODY}\n[a](gone.md#h) [b](gone.png) [c](0001-first.md) [d](#top) [e](https://x.y/z.md)\n"
        with tempfile.TemporaryDirectory() as tmp:
            (finding,) = _adr(Path(tmp), text)
            self.assertEqual((finding.code, finding.severity, finding.line), ("docs.broken_link", "error", 13))
            self.assertEqual(finding.message, "Broken link target 'gone.md#h'")


if __name__ == "__main__":
    unittest.main()
