import contextlib
import io
import json
import subprocess  # nosec B404
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from init_doc_framework import detect_layout, main, scaffold_repository

_HAS_JINJA2 = find_spec("jinja2") is not None
_HERE = Path(__file__).resolve()
_SKILLS_DIR = _HERE.parents[2]
_DRIFT_SCRIPT = _SKILLS_DIR / "find-doc-drift" / "scripts" / "find_doc_drift.py"
_ORIENT_SCRIPT = _SKILLS_DIR / "slice-session" / "scripts" / "slice_orient.py"


class WhenDetectingLayout(unittest.TestCase):
    def test_auto_defaults_to_maintainer_and_preserves_existing_docs_or_split(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            default_paths = detect_layout(root, "auto")
            self.assertEqual(default_paths.layout, "maintainer")
            self.assertEqual(default_paths.adr_dir_rel, "maintainer/adr")

            (root / "docs/adr").mkdir(parents=True)
            (root / "maintainer").mkdir(parents=True)
            split_paths = detect_layout(root, "auto")
            self.assertEqual(split_paths.layout, "split")
            self.assertEqual(split_paths.adr_dir_rel, "docs/adr")
            self.assertEqual(split_paths.prd_dir_rel, "maintainer/slices")

            (root / "docs/backlog.md").write_text("# Backlog\n", encoding="utf-8")
            self.assertEqual(detect_layout(root, "auto").layout, "docs")

    def test_rejects_unknown_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            detect_layout(Path(tmp), "unknown")


@unittest.skipUnless(_HAS_JINJA2, "jinja2 not installed; run tests via uv")
class WhenScaffoldingRepository(unittest.TestCase):
    def test_creates_six_files_is_idempotent_and_supports_dry_run_and_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dry = scaffold_repository(root, layout="docs", project="Demo", date="2026-12-12", dry_run=True)
            self.assertEqual(len(dry.created), 6)
            self.assertFalse((root / "docs/backlog.md").exists())

            first = scaffold_repository(root, layout="docs", project="Demo", date="2026-12-12")
            self.assertEqual(len(first.created), 6)
            self.assertEqual(first.skipped, [])
            self.assertEqual(first.overwritten, [])
            self.assertTrue((root / "docs/research/gaps.md").is_file())

            # Re-running without --force never clobbers existing files.
            (root / "docs/backlog.md").write_text("custom\n", encoding="utf-8")
            second = scaffold_repository(root, layout="docs", project="Demo", date="2026-12-12")
            self.assertEqual(second.created, [])
            self.assertEqual(len(second.skipped), 6)
            self.assertEqual((root / "docs/backlog.md").read_text(encoding="utf-8"), "custom\n")

            # Re-running with --force overwrites cleanly.
            forced = scaffold_repository(root, layout="docs", project="Demo", date="2026-12-12", force=True)
            self.assertEqual(len(forced.overwritten), 6)
            self.assertIn("SL-001", (root / "docs/backlog.md").read_text(encoding="utf-8"))

    def test_with_research_repos_and_split_arc42_and_custom_template_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as ovr:
            root = Path(tmp)
            override_dir = Path(ovr)
            (override_dir / "gaps.md.j2").write_text("# {{ project }} — Custom Gaps\n", encoding="utf-8")

            res = scaffold_repository(
                root,
                layout="split",
                project="SiteApp",
                date="2026-12-12",
                with_research=True,
                split_arc42=True,
                template_dir=override_dir,
            )
            self.assertEqual(len(res.created), 10)
            self.assertEqual((root / "maintainer/research/gaps.md").read_text(encoding="utf-8"), "# SiteApp — Custom Gaps\n")
            self.assertTrue((root / "maintainer/research/feature-census.md").is_file())
            self.assertTrue((root / "docs/architecture/building-blocks.md").is_file())
            tmpl = (root / "maintainer/slices/_TEMPLATE.md").read_text(encoding="utf-8")
            self.assertIn("## Who else implements this", tmpl)
            self.assertIn("## Implementation inventory", tmpl)
            backlog = (root / "maintainer/backlog.md").read_text(encoding="utf-8")
            self.assertIn("../docs/adr/", backlog)
            self.assertIn("GAP-NNN", backlog)

    def test_rejects_missing_template_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            scaffold_repository(Path(tmp), template_dir=Path("/nonexistent/template/dir"))

    @unittest.skipUnless(_DRIFT_SCRIPT.is_file() and _ORIENT_SCRIPT.is_file(), "sibling skills absent (e.g. isolated mutmut sandbox)")
    def test_every_scaffold_variant_passes_find_doc_drift_and_slice_orient_immediately(self) -> None:
        variants = (
            ("maintainer", False, False),
            ("maintainer", True, True),
            ("split", False, False),
            ("split", True, True),
            ("docs", False, False),
            ("docs", True, True),
        )
        for mode, split_arc42, with_research in variants:
            with self.subTest(layout=mode, split_arc42=split_arc42, with_research=with_research), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                scaffold_repository(
                    root,
                    layout=mode,
                    project="ProofApp",
                    date="2026-12-12",
                    split_arc42=split_arc42,
                    with_research=with_research,
                )

                drift_run = subprocess.run(  # noqa: S603  # nosec B603
                    [sys.executable, "-I", str(_DRIFT_SCRIPT), str(root)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(drift_run.returncode, 0, f"find_doc_drift failed:\n{drift_run.stdout}\n{drift_run.stderr}")
                self.assertEqual(drift_run.stdout.strip(), "")

                orient_run = subprocess.run(  # noqa: S603  # nosec B603
                    [sys.executable, "-I", str(_ORIENT_SCRIPT), str(root)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(orient_run.returncode, 0, orient_run.stderr)
                payload = json.loads(orient_run.stdout)
                self.assertEqual(payload["next_item"]["id"], "SL-001")
                self.assertFalse((root / "AGENTS.md").exists())
                self.assertFalse((root / "CLAUDE.md").exists())
                arch_rel = payload["layout"]["architecture"]
                self.assertIsNotNone(arch_rel)
                arch_text = (root / arch_rel).read_text(encoding="utf-8")
                self.assertIn("## 10. Quality requirements", arch_text)
                self.assertIn("find_doc_drift.py", arch_text)


@unittest.skipUnless(_HAS_JINJA2, "jinja2 not installed; run tests via uv")
class WhenInvokingCli(unittest.TestCase):
    def test_cli_outputs_json_and_exits_two_on_bad_path_or_template_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main([tmp, "--project", "CliApp", "--date", "2026-12-12", "--split-arc42"])
            self.assertEqual(rc, 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["project"], "CliApp")
            self.assertEqual(len(report["created"]), 9)

            err_td = io.StringIO()
            with contextlib.redirect_stderr(err_td):
                self.assertEqual(main([tmp, "--template-dir", "/nonexistent/templates"]), 2)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["/nonexistent/path/for/init-doc-framework"]), 2)


if __name__ == "__main__":
    unittest.main()
