#!/usr/bin/env python3
"""Deterministic, non-rigid audit for MADR + arc42 + vertical-slice backlog + ephemeral PRDs.

Auto-discovers common repository layouts (`docs/` or `maintainer/`, `slices/` or `prd/`,
`adr/`, `architecture.md`, `research_repo/` or `research_repos/`) with optional overrides
in `.engineering-kit.json`. Reports one JSON finding per line on stdout; errors go to stderr.
Exit 0 = clean at or above `--min-severity`, 1 = findings reported, 2 = bad input.

Stdlib only (Python 3.11+). Reads files and optional read-only git metadata; never mutates.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import tokenize
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

# Single source of truth for the doc-layout config name; slice_orient.py keeps its own copy (skills stay standalone).
CONFIG_FILE_NAME = ".engineering-kit.json"
_VALID_STATUSES = frozenset({"proposed", "accepted", "deprecated", "rejected", "superseded"})
_SEVERITY_RANK = {"warning": 0, "error": 1}

_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_ITEM_ID = re.compile(r"^([A-Z]+-?\d+[a-z0-9]*)$")
_PRD_FILE_ID = re.compile(r"^([A-Z]+-?\d+[a-z]?)-.*\.md$")
_ADR_NUM = re.compile(r"^(\d{4})-.*\.md$")
_SUPERSEDED_REF = re.compile(r"superseded\s+by\b.*?ADR-(\d{4})", re.IGNORECASE)
_EPHEMERAL_REF = re.compile(
    r"(?<![\w.-])(?:research_repos?/[A-Za-z0-9_.-]+/[^\s`)\"']*|"
    r"evidence/[A-Za-z0-9][^\s`)/]*)",
)
_CODE_EPHEMERAL_REF = re.compile(
    r"(?<![\w.-])(?:research_repos?/[A-Za-z0-9_.-]+/[^\s`)\"']*|"
    r"evidence/[A-Za-z0-9][^\s`)/]*|"
    r"(?:docs|maintainer)/(?:slices|prd)/[A-Z]+-\d+[^\s`)\"']*)",
)
_C_LINE_COMMENT = re.compile(r"(?:^|\s)(?<!:)//(.*)$")
_C_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CODE_SKIP_DIRS = frozenset({"node_modules", "dist", "build", "target", "out", "vendor", "coverage", "__pycache__", "mutants"})
_C_FAMILY_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".kt", ".kts", ".java", ".rs", ".go"})
_DEFAULT_CODE_DIRS = ("src", "app/src", "lib")
_BACKTICK_RESEARCH_PATH = re.compile(r"`(research_repos?/[A-Za-z0-9_.-]+/[^`\s]+)`")
_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")
_ARC42_RANGE = re.compile(r"\b(\d{1,2})\s*[–-]\s*(\d{1,2})\b")
_ARC42_NUM = re.compile(r"^(\d{1,2})(?:\.\d+)?(?:\.|\s|$)")
_PLACEHOLDER_RE = re.compile(
    r"\b(?:SL-0NN|ADR-0000|TBD|TKTK)\b|Closes:\s*GAP-NNN|\?\?\?|<capability\b",
)
_EXEMPT_SHIP_DEFAULT = ("R",)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    severity: str
    code: str
    message: str
    fix: str


@dataclass(frozen=True)
class RepoLayout:
    root: Path
    backlog: Path | None
    adr_dir: Path | None
    prd_dir: Path | None
    architecture: Path | None
    architecture_dir: Path | None
    research_dirs: tuple[Path, ...]
    code_dirs: tuple[Path, ...] = ()
    research_root: Path | None = None
    exempt_ship_prefixes: tuple[str, ...] = _EXEMPT_SHIP_DEFAULT


@dataclass(frozen=True)
class BacklogRow:
    item_id: str
    state_cell: str
    is_shipped: bool
    is_next: bool
    line_number: int
    row_bytes: int


def _first_existing(root: Path, candidates: Sequence[str], *, expect_dir: bool) -> Path | None:
    for rel in candidates:
        candidate = root / rel
        if expect_dir and candidate.is_dir():
            return candidate
        if not expect_dir and candidate.is_file():
            return candidate
    return None


def _load_config(root: Path) -> dict[str, object]:
    config_path = root / CONFIG_FILE_NAME
    if not config_path.is_file():
        return {}
    raw: object = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{config_path}: top-level JSON must be an object")
    top = cast(dict[object, object], raw)
    docs_cfg: object = top.get("docs", {})
    if not isinstance(docs_cfg, dict):
        raise ValueError(f"{config_path}: 'docs' must be an object")
    docs_map = cast(dict[object, object], docs_cfg)
    return {str(k): v for k, v in docs_map.items()}


def _configured_path(root: Path, cfg: dict[str, object], key: str) -> Path | None:
    val = cfg.get(key)
    if isinstance(val, str) and val.strip():
        return root / val.strip()
    return None


def _configured_list(cfg: dict[str, object], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    val = cfg.get(key)
    if not isinstance(val, list):
        return default
    items = cast(list[object], val)
    strings = [item for item in items if isinstance(item, str)]
    return tuple(strings) if len(strings) == len(items) else default


def discover_layout(root: Path, *, research_root: Path | None = None) -> RepoLayout:
    """Auto-discover doc framework paths under `root`, honoring `.engineering-kit.json` overrides."""
    cfg = _load_config(root)
    ref_base = research_root or root
    backlog = _configured_path(root, cfg, "backlog") or _first_existing(
        root, ("docs/backlog.md", "maintainer/backlog.md"), expect_dir=False,
    )
    adr_dir = _configured_path(root, cfg, "adr_dir") or _first_existing(
        root, ("docs/adr", "maintainer/adr"), expect_dir=True,
    )
    prd_dir = _configured_path(root, cfg, "prd_dir") or _first_existing(
        root, ("docs/slices", "maintainer/slices", "docs/prd", "maintainer/prd"), expect_dir=True,
    )
    architecture = _configured_path(root, cfg, "architecture") or _first_existing(
        root, ("docs/architecture.md", "maintainer/architecture.md"), expect_dir=False,
    )
    arch_dir: Path | None = None
    if architecture is not None and (architecture.parent / "architecture").is_dir():
        arch_dir = architecture.parent / "architecture"
    research_names = _configured_list(cfg, "research_dirs", ("research_repo", "research_repos"))
    research_dirs = tuple(ref_base / name for name in research_names if (ref_base / name).is_dir())
    code_names = _configured_list(cfg, "code_dirs", _DEFAULT_CODE_DIRS)
    code_dirs = tuple(root / name for name in code_names if (root / name).is_dir())
    exempt = _configured_list(cfg, "exempt_ship_prefixes", _EXEMPT_SHIP_DEFAULT)
    return RepoLayout(
        root=root,
        backlog=backlog,
        adr_dir=adr_dir,
        prd_dir=prd_dir,
        architecture=architecture,
        architecture_dir=arch_dir,
        research_dirs=research_dirs,
        code_dirs=code_dirs,
        research_root=ref_base,
        exempt_ship_prefixes=exempt,
    )


def _rel(root: Path, path: Path) -> str:
    if path.is_relative_to(root):
        return path.relative_to(root).as_posix()
    return path.as_posix()


def _iter_prose_lines(lines: Sequence[str]) -> list[tuple[int, str]]:
    """Return (1-based line_no, line) pairs outside fenced ``` code blocks."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for line_no, line in enumerate(lines, start=1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((line_no, line))
    return out


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in _UNESCAPED_PIPE.split(line)[1:-1]]


def _is_separator_row(cells: Sequence[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells)


def _header_indices(cells: Sequence[str]) -> tuple[int, int, bool] | None:
    id_col: int | None = None
    state_col: int | None = None
    is_milestone_table = False
    for idx, raw in enumerate(cells):
        name = raw.strip("`* ").lower()
        if name in {"id", "#", "milestone", "slice"} and id_col is None:
            id_col = idx
            is_milestone_table = name == "milestone"
        if name in {"state", "status"} and state_col is None:
            state_col = idx
    if id_col is None or state_col is None:
        return None
    return id_col, state_col, is_milestone_table


def _clean_item_id(cell: str, *, allow_label: bool = False) -> str | None:
    cleaned = cell.strip("`*~ ")
    match = _ITEM_ID.match(cleaned)
    if match:
        return match.group(1)
    if allow_label and cleaned:
        return cleaned
    return None


def parse_backlog_rows(markdown: str) -> list[BacklogRow]:
    """Parse ledger rows from markdown tables whose header names an ID/Milestone and State/Status column."""
    rows: list[BacklogRow] = []
    cols: tuple[int, int, bool] | None = None
    in_fence = False
    for line_no, line in enumerate(markdown.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped.startswith("|"):
            cols = None
            continue
        cells = _split_row(stripped)
        if _is_separator_row(cells):
            continue
        detected = _header_indices(cells)
        if detected is not None:
            cols = detected
            continue
        if cols is None or max(cols[0], cols[1]) >= len(cells):
            continue
        item_id = _clean_item_id(cells[cols[0]], allow_label=cols[2])
        if item_id is None:
            continue
        state_cell = cells[cols[1]]
        norm_state = state_cell.strip("`* ").lower()
        rows.append(BacklogRow(
            item_id=item_id,
            state_cell=state_cell,
            is_shipped=norm_state.startswith("shipped"),
            is_next="← next" in state_cell,
            line_number=line_no,
            row_bytes=len(line.encode("utf-8")),
        ))
    return rows


def _git_output(root: Path, *args: str) -> str | None:
    git_bin = shutil.which("git")
    if git_bin is None:
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    completed = subprocess.run(  # noqa: S603  # nosec B603
        [git_bin, "-C", str(root), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout


def _is_exempt_ship(item_id: str, prefixes: Sequence[str]) -> bool:
    return any(re.match(rf"^{re.escape(prefix)}\d+", item_id) for prefix in prefixes)


def _newly_shipped_staged_rows(layout: RepoLayout) -> list[BacklogRow]:
    if layout.backlog is None or layout.prd_dir is None:
        return []
    if (_git_output(layout.root, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
        return []
    backlog_rel = _rel(layout.root, layout.backlog)
    head_text = _git_output(layout.root, "show", f"HEAD:{backlog_rel}")
    staged_text = _git_output(layout.root, "show", f":{backlog_rel}")
    if head_text is None or staged_text is None:
        return []
    was_shipped = {r.item_id for r in parse_backlog_rows(head_text) if r.is_shipped}
    return [r for r in parse_backlog_rows(staged_text) if r.is_shipped and r.item_id not in was_shipped]


def _check_staged_ship_history(layout: RepoLayout) -> list[Finding]:
    if layout.backlog is None or layout.prd_dir is None:
        return []
    backlog_rel = _rel(layout.root, layout.backlog)
    prd_rel = _rel(layout.root, layout.prd_dir)
    findings: list[Finding] = []
    for row in _newly_shipped_staged_rows(layout):
        if _is_exempt_ship(row.item_id, layout.exempt_ship_prefixes):
            continue
        hist = _git_output(layout.root, "log", "-n", "1", "--format=%H", "--", f"{prd_rel}/{row.item_id}-*")
        if not (hist and hist.strip()):
            findings.append(Finding(
                path=backlog_rel,
                line=row.line_number,
                severity="error",
                code="backlog.shipped_without_prd_history",
                message=f"{row.item_id} marked shipped with no {prd_rel}/{row.item_id}-*.md in git history",
                fix=f"Commit the slice PRD before shipping {row.item_id}, or exempt its prefix in {CONFIG_FILE_NAME}",
            ))
    return findings


def _check_next_markers(backlog_rel: str, rows: Sequence[BacklogRow]) -> list[Finding]:
    marked = [r for r in rows if r.is_next]
    findings: list[Finding] = []
    if len(marked) > 1:
        names = ", ".join(f"{r.item_id} (L{r.line_number})" for r in marked)
        findings.append(Finding(
            path=backlog_rel,
            line=marked[1].line_number,
            severity="error",
            code="backlog.multiple_next",
            message=f"Multiple rows carry '← next': {names}",
            fix="Keep '← next' on at most one open row",
        ))
    for row in marked:
        if row.is_shipped:
            findings.append(Finding(
                path=backlog_rel,
                line=row.line_number,
                severity="error",
                code="backlog.shipped_marked_next",
                message=f"{row.item_id} is shipped but still carries '← next'",
                fix="Move '← next' to the next open row",
            ))
    return findings


def _check_dangling_prds(layout: RepoLayout, rows: Sequence[BacklogRow]) -> list[Finding]:
    if layout.prd_dir is None or not layout.prd_dir.is_dir():
        return []
    shipped_ids = {r.item_id for r in rows if r.is_shipped}
    findings: list[Finding] = []
    for prd_file in sorted(layout.prd_dir.glob("*.md")):
        if prd_file.name.startswith("_") or prd_file.name.lower() == "readme.md":
            continue
        match = _PRD_FILE_ID.match(prd_file.name)
        if match and match.group(1) in shipped_ids:
            findings.append(Finding(
                path=_rel(layout.root, prd_file),
                line=1,
                severity="error",
                code="backlog.dangling_prd",
                message=f"PRD stays on disk although {match.group(1)} is marked shipped",
                fix="Extract durable decisions into an ADR/comment, then delete the shipped PRD",
            ))
    return findings


def _check_oversized_rows(backlog_rel: str, rows: Sequence[BacklogRow], max_row_bytes: int) -> list[Finding]:
    if max_row_bytes <= 0:
        return []
    return [
        Finding(
            path=backlog_rel,
            line=row.line_number,
            severity="warning",
            code="backlog.oversized_row",
            message=f"{row.item_id} row is {row.row_bytes} bytes (limit {max_row_bytes})",
            fix="Trim inline history/notes from the ledger row; keep evidence in git or an ADR",
        )
        for row in rows
        if row.row_bytes > max_row_bytes
    ]


def check_backlog(
    layout: RepoLayout,
    *,
    max_row_bytes: int = 2000,
    git_staged: bool = False,
) -> tuple[list[Finding], list[BacklogRow]]:
    """Verify backlog pointer, PRD ship-deletion invariant, and optional row-size hygiene."""
    if layout.backlog is None or not layout.backlog.is_file():
        return [], []
    backlog_rel = _rel(layout.root, layout.backlog)
    rows = parse_backlog_rows(layout.backlog.read_text(encoding="utf-8"))
    findings = (
        _check_next_markers(backlog_rel, rows)
        + _check_dangling_prds(layout, rows)
        + _check_oversized_rows(backlog_rel, rows, max_row_bytes)
        + _check_relative_md_links(layout.backlog, backlog_rel, "docs.broken_link")
    )
    if git_staged:
        findings.extend(_check_staged_ship_history(layout))
    return findings, rows


def _is_placeholder_ref(token: str) -> bool:
    return any(marker in token for marker in ("<", "*", "…", "..."))


def _scan_ephemeral_refs(text: str, rel_path: str, code: str) -> list[Finding]:
    findings: list[Finding] = []
    for line_no, line in _iter_prose_lines(text.splitlines()):
        findings.extend(_line_ephemeral_refs(line, line_no, rel_path, code))
    return findings


def _line_ephemeral_refs(line: str, line_no: int, rel_path: str, code: str) -> list[Finding]:
    return [
        Finding(
            path=rel_path,
            line=line_no,
            severity="error",
            code=code,
            message=f"Durable doc cites ephemeral path {match.group(0)!r}",
            fix="Cite a durable source of truth (src/ path, spec, upstream URL, or ADR) instead",
        )
        for match in _EPHEMERAL_REF.finditer(line)
        if not _is_placeholder_ref(match.group(0))
    ]


def _parse_kv_line(line: str, *, strip_quotes: bool) -> tuple[str, str] | None:
    if ":" not in line:
        return None
    key, value = line.split(":", 1)
    cleaned_val = value.strip().strip("\"'") if strip_quotes else value.strip()
    return key.strip().lower(), cleaned_val


def _parse_frontmatter(lines: Sequence[str]) -> tuple[str | None, str | None]:
    fields: dict[str, str] = {}
    for raw in lines[1:]:
        line = raw.strip()
        if line == "---":
            break
        pair = _parse_kv_line(line, strip_quotes=True)
        if pair and pair[0] in {"status", "date"}:
            fields[pair[0]] = pair[1]
    return fields.get("status"), fields.get("date")


def _parse_adr_metadata(lines: Sequence[str]) -> tuple[str | None, str | None]:
    """Extract (status, date) from YAML frontmatter or header lines."""
    if lines and lines[0].strip() == "---":
        return _parse_frontmatter(lines)
    fields: dict[str, str] = {}
    for raw in lines:
        if raw.startswith("## "):
            break
        cleaned = raw.strip().lstrip("-* ").replace("**", "")
        pair = _parse_kv_line(cleaned, strip_quotes=False)
        if pair and pair[0] in {"status", "date"}:
            fields.setdefault(pair[0], pair[1])
    return fields.get("status"), fields.get("date")


def _adr_headings(lines: Sequence[str]) -> set[str]:
    headings: set[str] = set()
    for _, line in _iter_prose_lines(lines):
        match = _HEADING_RE.match(line)
        if match:
            headings.add(match.group(2).strip().lower())
    return headings


def _check_adr_status(rel_path: str, status: str | None, all_nums: set[str]) -> list[Finding]:
    if not status:
        return [Finding(
            path=rel_path,
            line=1,
            severity="error",
            code="adr.missing_status",
            message="ADR has no Status header or YAML frontmatter status field",
            fix="Add 'Status: accepted' (or YAML frontmatter 'status: accepted')",
        )]
    findings: list[Finding] = []
    token = re.split(r"[\s;,.:(]", status.lower())[0]
    if token not in _VALID_STATUSES:
        findings.append(Finding(
            path=rel_path,
            line=1,
            severity="warning",
            code="adr.invalid_status",
            message=f"Unrecognized MADR status {status!r}",
            fix="Use one of: proposed, accepted, deprecated, rejected, superseded",
        ))
    sup_match = _SUPERSEDED_REF.search(status)
    if sup_match and sup_match.group(1) not in all_nums:
        findings.append(Finding(
            path=rel_path,
            line=1,
            severity="error",
            code="adr.broken_supersedes",
            message=f"Status cites non-existent ADR-{sup_match.group(1)}",
            fix="Point 'superseded by' at an existing ADR number",
        ))
    return findings


def _has_heading(headings: set[str], prefixes: tuple[str, ...], *, exclude: str = "") -> bool:
    return any(heading != exclude and heading.startswith(prefixes) for heading in headings)


def _check_adr_sections(rel_path: str, lines: Sequence[str]) -> list[Finding]:
    headings = _adr_headings(lines)
    checks = (
        ("Context", _has_heading(headings, ("context",))),
        ("Decision", _has_heading(headings, ("decision",), exclude="decision drivers")),
        ("Consequences", any("consequence" in h for h in headings)),
    )
    missing = [name for name, ok in checks if not ok]
    if not missing:
        return []
    return [Finding(
        path=rel_path,
        line=1,
        severity="warning",
        code="adr.missing_core_section",
        message=f"ADR missing core MADR section(s): {', '.join(missing)}",
        fix="Include Context, Decision (or Decision Outcome), and Consequences headings",
    )]


def _check_single_adr(
    adr_file: Path,
    rel_path: str,
    num: str | None,
    all_nums: set[str],
) -> list[Finding]:
    text = adr_file.read_text(encoding="utf-8")
    lines = text.splitlines()
    status, date = _parse_adr_metadata(lines)
    findings = _check_adr_status(rel_path, status, all_nums)
    if not date:
        findings.append(Finding(
            path=rel_path,
            line=1,
            severity="warning",
            code="adr.missing_date",
            message="ADR has no Date header or YAML frontmatter date field",
            fix="Add 'Date: YYYY-MM-DD' (or YAML frontmatter 'date: YYYY-MM-DD')",
        ))
    findings.extend(_check_adr_sections(rel_path, lines))
    if num != "0001":
        findings.extend(_scan_ephemeral_refs(text, rel_path, "adr.ephemeral_reference"))
    findings.extend(_check_relative_md_links(adr_file, rel_path, "docs.broken_link"))
    return findings


def _duplicate_adr_findings(root: Path, by_num: dict[str, list[Path]]) -> list[Finding]:
    findings: list[Finding] = []
    for num, paths in sorted(by_num.items()):
        if len(paths) > 1:
            names = ", ".join(p.name for p in paths)
            findings.append(Finding(
                path=_rel(root, paths[1]),
                line=1,
                severity="error",
                code="adr.duplicate_number",
                message=f"Duplicate ADR number {num}: {names}",
                fix="Renumber the newer ADR and update references",
            ))
    return findings


def check_adrs(layout: RepoLayout) -> list[Finding]:
    """Validate MADR ADRs for numbering, metadata, core sections, supersession, and lifetime boundary."""
    if layout.adr_dir is None or not layout.adr_dir.is_dir():
        return []
    by_num: dict[str, list[Path]] = {}
    parsed: list[tuple[Path, str | None]] = []
    for adr_file in sorted(layout.adr_dir.glob("*.md")):
        if adr_file.name.lower() in {"0000-template.md", "readme.md", "index.md"}:
            continue
        match = _ADR_NUM.match(adr_file.name)
        num = match.group(1) if match else None
        parsed.append((adr_file, num))
        if num is not None:
            by_num.setdefault(num, []).append(adr_file)

    all_nums = set(by_num)
    findings = _duplicate_adr_findings(layout.root, by_num)
    for adr_file, num in parsed:
        rel_path = _rel(layout.root, adr_file)
        if num is None:
            findings.append(Finding(
                path=rel_path,
                line=1,
                severity="warning",
                code="adr.bad_filename",
                message="ADR filename does not match NNNN-slug.md",
                fix="Rename to a 4-digit prefix like 0042-short-title.md",
            ))
        findings.extend(_check_single_adr(adr_file, rel_path, num, all_nums))
    return findings


def _sections_from_heading(title: str) -> set[int]:
    found: set[int] = set()
    for r_start, r_end in _ARC42_RANGE.findall(title):
        lo, hi = int(r_start), int(r_end)
        if 1 <= lo <= hi <= 12:
            found.update(range(lo, hi + 1))
    num_match = _ARC42_NUM.match(title)
    if num_match and 1 <= int(num_match.group(1)) <= 12:
        found.add(int(num_match.group(1)))
    lower = title.lower()
    keywords = (
        ("glossary", 12),
        ("building block", 5),
        ("runtime", 6),
        ("deployment", 7),
        ("cross-cutting", 8),
        ("crosscutting", 8),
    )
    for word, sec_num in keywords:
        if word in lower:
            found.add(sec_num)
    return found


def _sections_from_table_row(line: str) -> set[int]:
    cells = _split_row(line)
    if not cells:
        return set()
    first = cells[0]
    found: set[int] = set()
    for r_start, r_end in _ARC42_RANGE.findall(first):
        lo, hi = int(r_start), int(r_end)
        if 1 <= lo <= hi <= 12:
            found.update(range(lo, hi + 1))
    for tok in re.findall(r"\b(\d{1,2})\b", first):
        if 1 <= int(tok) <= 12:
            found.add(int(tok))
    return found


def _extract_arc42_sections(text: str) -> set[int]:
    sections: set[int] = set()
    for _, line in _iter_prose_lines(text.splitlines()):
        stripped = line.strip()
        match = _HEADING_RE.match(stripped)
        if match:
            sections.update(_sections_from_heading(match.group(2).strip()))
            continue
        if stripped.startswith("|"):
            sections.update(_sections_from_table_row(stripped))
    return sections


def _broken_links_in_line(
    doc_file: Path,
    doc_rel: str,
    line_no: int,
    line: str,
    code: str,
    *,
    md_only: bool,
) -> list[Finding]:
    findings: list[Finding] = []
    for target in _MD_LINK.findall(line):
        if target.startswith(("http://", "https://", "mailto:", "#")) or _is_placeholder_ref(target):
            continue
        target_file = target.split("#", 1)[0]
        if not target_file:
            continue
        if md_only and not target_file.endswith(".md"):
            continue
        if not (doc_file.parent / target_file).resolve().exists():
            findings.append(Finding(
                path=doc_rel,
                line=line_no,
                severity="error",
                code=code,
                message=f"Broken link target {target!r}",
                fix="Fix the relative path or create the linked document",
            ))
    return findings


def _check_relative_md_links(doc_file: Path, doc_rel: str, code: str) -> list[Finding]:
    findings: list[Finding] = []
    for line_no, line in _iter_prose_lines(doc_file.read_text(encoding="utf-8").splitlines()):
        findings.extend(_broken_links_in_line(doc_file, doc_rel, line_no, line, code, md_only=True))
    return findings


def _check_arc42_links(entry: Path, entry_rel: str, entry_text: str) -> list[Finding]:
    findings: list[Finding] = []
    for line_no, line in _iter_prose_lines(entry_text.splitlines()):
        findings.extend(_broken_links_in_line(entry, entry_rel, line_no, line, "arc42.broken_split_link", md_only=False))
    return findings


def check_arc42(layout: RepoLayout) -> list[Finding]:
    """Validate arc42 architecture entry, split-file links, section coverage, and lifetime boundary."""
    if layout.architecture is None or not layout.architecture.is_file():
        return [Finding(
            path="docs/architecture.md",
            line=1,
            severity="warning",
            code="arc42.missing_entry",
            message="No arc42 architecture.md found under docs/ or maintainer/",
            fix="Add docs/architecture.md (or maintainer/architecture.md) following arc42",
        )]
    entry = layout.architecture
    entry_rel = _rel(layout.root, entry)
    findings = _check_arc42_links(entry, entry_rel, entry.read_text(encoding="utf-8"))

    files_to_scan = [entry]
    if layout.architecture_dir is not None and layout.architecture_dir.is_dir():
        files_to_scan.extend(sorted(layout.architecture_dir.glob("*.md")))

    covered: set[int] = set()
    for doc_file in files_to_scan:
        doc_text = doc_file.read_text(encoding="utf-8")
        doc_rel = _rel(layout.root, doc_file)
        covered.update(_extract_arc42_sections(doc_text))
        findings.extend(_scan_ephemeral_refs(doc_text, doc_rel, "arc42.ephemeral_reference"))
        if doc_file != entry:
            findings.extend(_check_relative_md_links(doc_file, doc_rel, "docs.broken_link"))

    core_sections = {1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12}
    missing = sorted(core_sections - covered)
    if missing:
        findings.append(Finding(
            path=entry_rel,
            line=1,
            severity="warning",
            code="arc42.missing_sections",
            message=f"arc42 core section(s) not detected across architecture docs: {', '.join(f'§{n}' for n in missing)}",
            fix="Add the missing arc42 section headings or map them in architecture.md",
        ))
    return findings


def _normalize_ref_path(raw: str) -> str | None:
    if any(ch in raw for ch in ("*", "<", ">", "…", "...", "{", "}")):
        return None
    cleaned = re.sub(r"[:~]\d+(?:-\d+)?$", "", raw).rstrip("/")
    parts = cleaned.split("/")
    if len(parts) < 3:
        return None
    return cleaned


def _check_prd_sections(rel_path: str, lines: Sequence[str], has_research: bool) -> list[Finding]:
    headings = _adr_headings(lines)
    required: list[tuple[str, tuple[str, ...]]] = [
        ("Outcome", ("outcome",)),
        ("Demo / Exit gate", ("demo", "exit gate")),
        ("Tasks", ("tasks",)),
    ]
    if has_research:
        required.extend([
            ("Who else implements this", ("who else implements",)),
            ("Implementation inventory", ("implementation inventory",)),
            ("Gap analysis", ("gap analysis",)),
        ])
    missing = [name for name, prefixes in required if not _has_heading(headings, prefixes)]
    if not missing:
        return []
    return [Finding(
        path=rel_path,
        line=1,
        severity="warning",
        code="prd.missing_section",
        message=f"Active PRD missing section(s): {', '.join(missing)}",
        fix="Fill in the missing sections before starting implementation",
    )]


def _check_prd_lines(layout: RepoLayout, rel_path: str, lines: Sequence[str]) -> list[Finding]:
    findings: list[Finding] = []
    in_fence = False
    for line_no, line in enumerate(lines, start=1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _PLACEHOLDER_RE.search(line):
            findings.append(Finding(
                path=rel_path,
                line=line_no,
                severity="warning",
                code="prd.unresolved_placeholder",
                message="Unresolved template placeholder found in active PRD",
                fix="Replace placeholder text with verified details before coding",
            ))
        if layout.research_dirs:
            findings.extend(_check_line_ref_paths(layout.research_root or layout.root, rel_path, line_no, line))
    return findings


def _check_line_ref_paths(root: Path, rel_path: str, line_no: int, line: str) -> list[Finding]:
    findings: list[Finding] = []
    for raw_ref in _BACKTICK_RESEARCH_PATH.findall(line):
        norm = _normalize_ref_path(raw_ref)
        if norm is not None and not (root / norm).exists():
            findings.append(Finding(
                path=rel_path,
                line=line_no,
                severity="error",
                code="prd.missing_reference_path",
                message=f"Cited reference path does not exist on disk: {norm}",
                fix="Verify the path with `test -e` and correct or remove the stale citation",
            ))
    return findings


def _check_single_prd(
    layout: RepoLayout,
    prd_file: Path,
    backlog_ids: set[str],
) -> list[Finding]:
    rel_path = _rel(layout.root, prd_file)
    lines = prd_file.read_text(encoding="utf-8").splitlines()
    findings: list[Finding] = []
    match = _PRD_FILE_ID.match(prd_file.name)
    if match and backlog_ids and match.group(1) not in backlog_ids:
        findings.append(Finding(
            path=rel_path,
            line=1,
            severity="warning",
            code="prd.unmapped_id",
            message=f"Active PRD {match.group(1)} has no matching row in backlog.md",
            fix="Add the row to backlog.md or align the PRD filename ID",
        ))
    findings.extend(_check_prd_sections(rel_path, lines, bool(layout.research_dirs)))
    findings.extend(_check_prd_lines(layout, rel_path, lines))
    return findings


def check_prds(layout: RepoLayout, backlog_rows: Sequence[BacklogRow]) -> list[Finding]:
    """Validate active slice PRDs for mandatory sections, placeholders, and live reference paths."""
    if layout.prd_dir is None or not layout.prd_dir.is_dir():
        return []
    backlog_ids = {r.item_id for r in backlog_rows}
    findings: list[Finding] = []
    for prd_file in sorted(layout.prd_dir.glob("*.md")):
        if prd_file.name.startswith("_") or prd_file.name.lower() == "readme.md":
            continue
        findings.extend(_check_single_prd(layout, prd_file, backlog_ids))
    return findings


def _git_archive_bytes(root: Path, rev: str, pathspecs: Sequence[str]) -> bytes:
    git_bin = shutil.which("git")
    if git_bin is None:
        raise ValueError("git is not installed on PATH; --rev requires git")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    completed = subprocess.run(  # noqa: S603  # nosec B603
        [git_bin, "-C", str(root), "archive", "--format=tar", rev, "--", *pathspecs],
        env=env,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        err = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"git archive {rev!r} failed: {err}")
    return completed.stdout


def _configured_top_dirs(cfg_raw: str | None, top_entries: set[str]) -> set[str]:
    if cfg_raw is None:
        return set()
    parsed: object = json.loads(cfg_raw)
    if not isinstance(parsed, dict):
        return set()
    docs_obj = cast(dict[object, object], parsed).get("docs", {})
    if not isinstance(docs_obj, dict):
        return set()
    dirs: set[str] = set()
    for val in cast(dict[object, object], docs_obj).values():
        if not isinstance(val, str):
            continue
        cleaned = val.strip()
        top_seg = cleaned.split("/", 1)[0] if cleaned else ""
        if top_seg in top_entries:
            dirs.add(top_seg)
    return dirs


def _python_comment_spans(text: str, rel_path: str) -> list[tuple[int, str]]:
    spans: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                spans.append((tok.start[0], tok.string))
    except tokenize.TokenError as exc:
        print(f"warning: {rel_path}: tokenize failed ({exc}); partial comments scanned", file=sys.stderr)
        return spans
    return spans


def _c_family_comment_spans(text: str) -> list[tuple[int, str]]:
    spans: list[tuple[int, str]] = []
    for match in _C_BLOCK_COMMENT.finditer(text):
        start_line = text.count("\n", 0, match.start()) + 1
        spans.append((start_line, match.group(0)))
    for line_no, line in enumerate(text.splitlines(), start=1):
        line_match = _C_LINE_COMMENT.search(line)
        if line_match:
            spans.append((line_no, line_match.group(1)))
    return spans


def _comment_ephemeral_findings(rel_path: str, line_no: int, comment: str) -> list[Finding]:
    return [
        Finding(
            path=rel_path,
            line=line_no,
            severity="error",
            code="code.ephemeral_citation",
            message=f"Code comment cites ephemeral path {match.group(0)!r}",
            fix="State the fact standalone and cite an ADR, src/ path, or upstream spec instead",
        )
        for match in _CODE_EPHEMERAL_REF.finditer(comment)
        if not _is_placeholder_ref(match.group(0))
    ]


def _scan_code_file(root: Path, src_file: Path) -> list[Finding]:
    text = src_file.read_text(encoding="utf-8", errors="ignore")
    rel_path = _rel(root, src_file)
    spans = _python_comment_spans(text, rel_path) if src_file.suffix == ".py" else _c_family_comment_spans(text)
    findings: list[Finding] = []
    for line_no, comment in spans:
        findings.extend(_comment_ephemeral_findings(rel_path, line_no, comment))
    return findings


def _iter_code_files(code_dir: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(code_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix != ".py" and path.suffix not in _C_FAMILY_SUFFIXES:
            continue
        rel_parts = path.relative_to(code_dir).parts
        if any(part.startswith(".") or part in _CODE_SKIP_DIRS for part in rel_parts):
            continue
        found.append(path)
    return found


def check_code_comments(layout: RepoLayout) -> list[Finding]:
    """Ensure source comments never cite ephemeral PRDs, evidence runs, or research_repo paths."""
    findings: list[Finding] = []
    for code_dir in layout.code_dirs:
        for src_file in _iter_code_files(code_dir):
            findings.extend(_scan_code_file(layout.root, src_file))
    return findings


def _rev_archive_pathspecs(root: Path, rev: str, *, scope: str) -> list[str]:
    tree_listing = _git_output(root, "ls-tree", "--name-only", rev)
    if tree_listing is None:
        raise ValueError(f"{root}: unknown git revision {rev!r}")
    top_entries = set(tree_listing.splitlines())
    base_candidates = {"docs", "maintainer", CONFIG_FILE_NAME}
    if scope in {"all", "code"}:
        base_candidates.update({"src", "app", "lib"})
    root_markdown = {entry for entry in top_entries if entry.endswith(".md")}
    wanted: set[str] = (top_entries & base_candidates) | root_markdown
    cfg_raw = _git_output(root, "show", f"{rev}:{CONFIG_FILE_NAME}") if CONFIG_FILE_NAME in top_entries else None
    wanted.update(_configured_top_dirs(cfg_raw, top_entries))
    if not wanted:
        raise FileNotFoundError(f"{root}@{rev}: no docs/ or maintainer/ tree found")
    return sorted(wanted)


def _extract_tar_safely(tar_bytes: bytes, dest: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
        archive.extractall(dest, filter="data")  # noqa: S202  # nosec B202


def run_audit(
    root: Path,
    *,
    scope: str = "all",
    max_row_bytes: int = 2000,
    git_staged: bool = False,
    rev: str | None = None,
) -> list[Finding]:
    """Run selected deterministic doc-framework checks against `root` (or committed `rev`)."""
    if rev is not None:
        pathspecs = _rev_archive_pathspecs(root, rev, scope=scope)
        tar_bytes = _git_archive_bytes(root, rev, pathspecs)
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp)
            _extract_tar_safely(tar_bytes, snap)
            return _run_audit_on_tree(snap, research_root=root, scope=scope, max_row_bytes=max_row_bytes, git_staged=False)
    return _run_audit_on_tree(root, research_root=root, scope=scope, max_row_bytes=max_row_bytes, git_staged=git_staged)


def _run_audit_on_tree(
    root: Path,
    *,
    research_root: Path,
    scope: str,
    max_row_bytes: int,
    git_staged: bool,
) -> list[Finding]:
    layout = discover_layout(root, research_root=research_root)
    if not any((layout.backlog, layout.adr_dir, layout.prd_dir, layout.architecture, layout.code_dirs)):
        raise FileNotFoundError(
            f"{root}: no backlog.md, adr/, slices/prd/, architecture.md, or code dirs found",
        )
    findings: list[Finding] = []
    backlog_rows: list[BacklogRow] = []
    if scope in {"all", "backlog", "prd"}:
        b_findings, backlog_rows = check_backlog(layout, max_row_bytes=max_row_bytes, git_staged=git_staged)
        if scope in {"all", "backlog"}:
            findings.extend(b_findings)
    if scope in {"all", "adr"}:
        findings.extend(check_adrs(layout))
    if scope in {"all", "arc42"}:
        findings.extend(check_arc42(layout))
    if scope in {"all", "prd"}:
        findings.extend(check_prds(layout, backlog_rows))
    if scope in {"all", "code"}:
        findings.extend(check_code_comments(layout))
    return findings


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit MADR ADRs, arc42 architecture, backlog lifecycle, active slice PRDs, and code comments.",
    )
    parser.add_argument("root", nargs="?", default=".", help="Repository root directory (default: .)")
    parser.add_argument(
        "--scope",
        choices=("all", "backlog", "adr", "arc42", "prd", "code"),
        default="all",
        help="Check subset to run (default: all)",
    )
    parser.add_argument(
        "--min-severity",
        choices=("warning", "error"),
        default="warning",
        help="Minimum severity to report and exit 1 on (default: warning)",
    )
    parser.add_argument(
        "--max-row-bytes",
        type=int,
        default=2000,
        help="Warn when a backlog ledger row exceeds this byte size; 0 disables (default: 2000)",
    )
    parser.add_argument(
        "--git-staged",
        action="store_true",
        help="Also verify newly staged shipped rows have PRD history in git",
    )
    parser.add_argument(
        "--rev",
        default=None,
        help="Audit a committed git revision via lock-free git archive instead of the live working tree",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Append a trailing JSON summary line when findings are emitted (useful when callers truncate stdout)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    try:
        findings = run_audit(
            root,
            scope=args.scope,
            max_row_bytes=args.max_row_bytes,
            git_staged=args.git_staged,
            rev=args.rev,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    floor = _SEVERITY_RANK[args.min_severity]
    emitted = [f for f in findings if _SEVERITY_RANK[f.severity] >= floor]
    for finding in emitted:
        print(json.dumps(asdict(finding)))
    if emitted and args.summary:
        summary: dict[str, object] = {
            "summary": True,
            "errors": sum(1 for f in emitted if f.severity == "error"),
            "warnings": sum(1 for f in emitted if f.severity == "warning"),
        }
        if args.rev:
            summary["rev"] = args.rev
        print(json.dumps(summary))
    return 1 if emitted else 0


if __name__ == "__main__":
    sys.exit(main())
