"""Shared fixtures for the find_doc_drift test modules (kept out of the test files to stay under 500 lines each)."""
import contextlib
import io
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

from find_doc_drift import Finding, main


def write_file(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def minimal_clean_repo(root: Path, *, layout: str = "docs") -> None:
    base = layout
    write_file(
        root,
        f"{base}/backlog.md",
        "# Backlog\n\n| ID | Capability | State |\n| --- | --- | --- |\n"
        "| SL-001 | Shipped thing | shipped |\n"
        "| SL-002 | Next thing | **open ← next** |\n",
    )
    write_file(
        root,
        f"{base}/adr/0000-template.md",
        "# ADR-0000 — Template\n\nStatus: proposed\nDate: YYYY-MM-DD\n",
    )
    write_file(
        root,
        f"{base}/adr/0001-record-architecture-decisions.md",
        "# ADR-0001 — Split durable from ephemeral\n\nStatus: accepted\nDate: 2026-01-01\n\n"
        "## Context\nNever cite `research_repo/foo/bar.ts`.\n\n## Decision\nSplit.\n\n## Consequences\nClean.\n",
    )
    write_file(
        root,
        f"{base}/adr/0002-use-sqlite.md",
        "---\nstatus: accepted\ndate: 2026-01-02\n---\n\n# ADR-0002 — Use SQLite\n\n"
        "## Context and Problem Statement\nLocal store.\n\n## Decision Outcome\nSQLite.\n\n### Consequences\nFast.\n",
    )
    write_file(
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
    write_file(root, f"{base}/architecture/building-blocks.md", "## 5.1 Components\n")
    write_file(root, f"{base}/architecture/runtime-views.md", "## 6.1 Flow\n")
    write_file(root, f"{base}/architecture/cross-cutting.md", "## 8.1 Logging\n## 12. Glossary\n")
    write_file(
        root,
        f"{base}/slices/SL-002-next-thing.md",
        "# SL-002 — Next thing\n\n## Outcome\nWorks.\n\n## Demo\n1. Run.\n\n## Tasks\n- [ ] T1 — Do it.\n",
    )


def finding_codes(findings: list[Finding]) -> list[str]:
    for finding in findings:
        if not finding.fix.strip():
            raise AssertionError(f"{finding.code} missing actionable fix: {finding!r}")
    return [f.code for f in findings]


def run_git(root: Path, *args: str) -> None:
    git_bin = shutil.which("git")
    if git_bin is None:
        raise FileNotFoundError("git executable not found on PATH; these tests need git")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"})
    subprocess.run([git_bin, "-C", str(root), *args], env=env, check=True)  # noqa: S603  # nosec B603


def commit_all(root: Path, message: str = "snapshot") -> None:
    """Commit the whole working tree, initialising the repository on first use."""
    if not (root / ".git").exists():
        run_git(root, "init", "-q")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", message)


def run_cli(*argv: str) -> tuple[int, str, str]:
    """Invoke `main` and return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(list(argv))
    return rc, out.getvalue(), err.getvalue()
