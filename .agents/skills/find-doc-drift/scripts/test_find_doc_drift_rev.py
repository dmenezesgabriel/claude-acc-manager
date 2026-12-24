"""`--rev` snapshot behaviour: the path the fleet's required CI check (`ekit drift . --rev HEAD`) runs."""
import json
import tempfile
import unittest
from pathlib import Path

from doc_drift_support import commit_all, finding_codes, minimal_clean_repo, run_cli, write_file
from find_doc_drift import CONFIG_FILE_NAME, run_audit

_LEAKING_ADR = (
    "# ADR-0002 — Leak\n\nStatus: accepted\nDate: 2026-01-02\n\n"
    "## Context\nSee `research_repos/foo/bar.ts`.\n\n## Decision\nx\n\n## Consequences\ny\n"
)


def _custom_layout_repo(root: Path) -> None:
    """Docs live under `handbook/` and `decisions/`, found only through `CONFIG_FILE_NAME`."""
    write_file(root, "handbook/board.md", "| ID | Capability | State |\n| --- | --- | --- |\n| SL-001 | A | open ← next |\n")
    write_file(root, "decisions/0002-leak.md", _LEAKING_ADR)
    config = {"docs": {"backlog": "handbook/board.md", "adr_dir": "decisions"}}
    write_file(root, CONFIG_FILE_NAME, json.dumps(config))


class WhenAuditingConfiguredDocPathsAtRev(unittest.TestCase):
    def test_finds_planted_error_in_config_overridden_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            commit_all(root)
            findings = run_audit(root, scope="adr", rev="HEAD")
            self.assertEqual(finding_codes(findings), ["adr.ephemeral_reference"])
            self.assertEqual(findings[0].path, "decisions/0002-leak.md")

    def test_exit_code_and_stdout_match_the_live_tree_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            commit_all(root)
            rc_rev, out_rev, _ = run_cli(str(root), "--rev", "HEAD", "--scope", "adr")
            rc_live, out_live, _ = run_cli(str(root), "--scope", "adr")
            self.assertEqual((rc_rev, rc_live), (1, 1))
            self.assertEqual(out_rev, out_live)
            self.assertEqual(json.loads(out_rev)["code"], "adr.ephemeral_reference")

    def test_audits_every_configured_top_level_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            write_file(root, "specs/SL-009-x.md", "# SL-009\n\nTBD\n")
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": {
                "backlog": "handbook/board.md", "adr_dir": "decisions", "prd_dir": "specs",
            }}))
            commit_all(root)
            codes = set(finding_codes(run_audit(root, rev="HEAD")))
            self.assertLessEqual({"adr.ephemeral_reference", "prd.unresolved_placeholder", "prd.unmapped_id"}, codes)

    def test_trims_whitespace_around_configured_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": {"adr_dir": "  decisions  "}}))
            commit_all(root)
            self.assertEqual(finding_codes(run_audit(root, scope="adr", rev="HEAD")), ["adr.ephemeral_reference"])

    def test_config_entries_that_are_not_paths_do_not_break_the_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            docs = {"adr_dir": "decisions", "research_dirs": ["refs"], "exempt_ship_prefixes": 3, "backlog": "", "code_dirs": "src/"}
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": docs}))
            commit_all(root)
            self.assertEqual(finding_codes(run_audit(root, scope="adr", rev="HEAD")), ["adr.ephemeral_reference"])

    def test_only_the_first_path_segment_of_a_nested_config_value_is_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            write_file(root, "handbook/records/adr/0002-leak.md", _LEAKING_ADR)
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": {"adr_dir": "handbook/records/adr"}}))
            commit_all(root)
            findings = run_audit(root, scope="adr", rev="HEAD")
            self.assertEqual([f.path for f in findings], ["handbook/records/adr/0002-leak.md"])

    def test_non_string_config_values_before_a_path_do_not_hide_later_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _custom_layout_repo(root)
            docs = {"code_dirs": ["src"], "exempt_ship_prefixes": 3, "adr_dir": "decisions"}
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": docs}))
            commit_all(root)
            self.assertEqual(finding_codes(run_audit(root, scope="adr", rev="HEAD")), ["adr.ephemeral_reference"])

    def test_configured_dir_missing_from_the_revision_is_not_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": {"adr_dir": "ghost/adr"}}))
            commit_all(root)
            write_file(root, "ghost/adr/0003-wip.md", _LEAKING_ADR)  # uncommitted: must stay invisible
            self.assertEqual(run_audit(root, scope="adr", rev="HEAD"), [])

    def test_config_whose_top_level_json_is_not_an_object_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, CONFIG_FILE_NAME, json.dumps(["not-an-object"]))
            commit_all(root)
            rc, out, err = run_cli(str(root), "--rev", "HEAD")
            self.assertEqual((rc, out), (2, ""))
            self.assertIn("top-level JSON must be an object", err)

    def test_config_whose_docs_key_is_not_an_object_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, CONFIG_FILE_NAME, json.dumps({"docs": "oops"}))
            commit_all(root)
            rc, _, err = run_cli(str(root), "--rev", "HEAD")
            self.assertEqual(rc, 2)
            self.assertIn("'docs' must be an object", err)

    def test_malformed_config_json_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, CONFIG_FILE_NAME, "{not json")
            commit_all(root)
            rc, out, err = run_cli(str(root), "--rev", "HEAD")
            self.assertEqual((rc, out), (2, ""))
            self.assertTrue(err.startswith("error:"))


class WhenSelectingTreesToArchiveAtRev(unittest.TestCase):
    def test_audits_maintainer_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root, layout="maintainer")
            write_file(root, "maintainer/adr/0003-leak.md", _LEAKING_ADR.replace("ADR-0002", "ADR-0003"))
            commit_all(root)
            findings = run_audit(root, scope="adr", rev="HEAD")
            self.assertEqual([(f.code, f.path) for f in findings], [("adr.ephemeral_reference", "maintainer/adr/0003-leak.md")])

    def test_code_scope_archives_src_app_and_lib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            for rel in ("src/a.py", "app/src/b.py", "lib/c.py"):
                write_file(root, rel, "# leak: research_repos/demo/x.py\n")
            commit_all(root)
            paths = sorted(f.path for f in run_audit(root, scope="code", rev="HEAD"))
            self.assertEqual(paths, ["app/src/b.py", "lib/c.py", "src/a.py"])

    def test_default_scope_audits_docs_and_code_together(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, "docs/adr/0003-leak.md", _LEAKING_ADR.replace("ADR-0002", "ADR-0003"))
            write_file(root, "src/a.py", "# leak: research_repos/demo/x.py\n")
            commit_all(root)
            codes = sorted(f.code for f in run_audit(root, rev="HEAD"))
            self.assertEqual(codes, ["adr.ephemeral_reference", "code.ephemeral_citation"])

    def test_code_scope_audits_code_dir_without_any_docs_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "src/a.py", "# leak: research_repos/demo/x.py\n")
            commit_all(root)
            self.assertEqual(finding_codes(run_audit(root, scope="code", rev="HEAD")), ["code.ephemeral_citation"])

    def test_doc_scopes_leave_code_out_of_the_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "src/a.py", "# leak: research_repos/demo/x.py\n")
            commit_all(root)
            rc, _, err = run_cli(str(root), "--rev", "HEAD", "--scope", "adr")
            self.assertEqual(rc, 2)
            self.assertIn("no docs/ or maintainer/ tree found", err)

    def test_root_markdown_is_archived_so_links_into_it_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            backlog = "[x](../GUIDE.md)\n\n| ID | Capability | State |\n| --- | --- | --- |\n| SL-002 | N | open ← next |\n"
            write_file(root, "docs/backlog.md", backlog)
            commit_all(root)
            self.assertEqual([f.code for f in run_audit(root, scope="backlog", rev="HEAD") if f.code == "docs.broken_link"], ["docs.broken_link"])
            write_file(root, "GUIDE.md", "# Guide\n")
            commit_all(root)
            self.assertEqual(run_audit(root, scope="backlog", rev="HEAD"), [])

    def test_tree_without_docs_or_markdown_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_file(root, "notes.txt", "nothing\n")
            commit_all(root)
            rc, out, err = run_cli(str(root), "--rev", "HEAD")
            self.assertEqual((rc, out), (2, ""))
            self.assertIn(f"{root.resolve()}@HEAD: no docs/ or maintainer/ tree found", err)

    def test_unknown_revision_names_the_revision_in_the_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            commit_all(root)
            rc, out, err = run_cli(str(root), "--rev", "no-such-ref")
            self.assertEqual((rc, out), (2, ""))
            self.assertIn("unknown git revision 'no-such-ref'", err)

    def test_audits_an_older_commit_not_the_working_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            commit_all(root, "clean")
            write_file(root, "docs/adr/0003-leak.md", _LEAKING_ADR.replace("ADR-0002", "ADR-0003"))
            commit_all(root, "leak")
            self.assertEqual(run_audit(root, scope="adr", rev="HEAD~1"), [])
            self.assertEqual(finding_codes(run_audit(root, scope="adr", rev="HEAD")), ["adr.ephemeral_reference"])


class WhenPrdCitesReferencePathsAtRev(unittest.TestCase):
    def test_resolves_citations_against_the_live_research_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            minimal_clean_repo(root)
            write_file(root, "research_repos/demo/real.ts", "export const ok = 1;\n")
            write_file(
                root,
                "docs/slices/SL-002-next-thing.md",
                "# SL-002\n\n## Outcome\nUses `research_repos/demo/real.ts:7` and `research_repos/demo/gone.ts`.\n\n"
                "## Demo\n1\n\n## Tasks\n- [ ] T1\n\n## Who else implements this\nx\n\n## Implementation inventory\nx\n\n## Gap analysis\nx\n",
            )
            commit_all(root)
            findings = run_audit(root, scope="prd", rev="HEAD")
            self.assertEqual([(f.code, f.line) for f in findings], [("prd.missing_reference_path", 4)])
            self.assertIn("research_repos/demo/gone.ts", findings[0].message)
