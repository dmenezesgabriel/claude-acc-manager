#!/usr/bin/env python3
"""Deterministic clean-session orientation and compact MADR ADR index.

Replaces multi-command startup greps and full-backlog reads with one structured JSON
snapshot: discovered doc layout, git working-tree state, active `← next` backlog item,
its PRD path, first unchecked task, referenced ADR/GAP IDs, and backlog size stats.
With `--adr-index`, emits a 1-line-per-ADR catalog from `adr/*.md` (JSON or Markdown).

Stdlib only (Python 3.11+). Read-only; never mutates the repository.
Exit 0 = ok, 2 = bad input or no doc framework detected.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

# Single source of truth for the doc-layout config name; find_doc_drift.py keeps its own copy (skills stay standalone).
CONFIG_FILE_NAME = ".engineering-kit.json"

_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_ITEM_ID = re.compile(r"^([A-Z]+-?\d+[a-z0-9]*)$")
_ADR_NUM = re.compile(r"^(\d{4})-.*\.md$")
_ADR_REF = re.compile(r"\bADR-\d{4}\b")
_GAP_REF = re.compile(r"\bGAP-\d+\b")
_TASK_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s+(.+?)\s*$")


@dataclass(frozen=True)
class RepoLayout:
    root: Path
    backlog: Path | None
    adr_dir: Path | None
    prd_dir: Path | None
    architecture: Path | None
    research_dirs: tuple[Path, ...]


@dataclass(frozen=True)
class BacklogItem:
    item_id: str
    summary: str
    state: str
    is_shipped: bool
    is_next: bool
    line_number: int
    row_bytes: int


@dataclass(frozen=True)
class AdrSummary:
    id: str
    status: str
    date: str
    title: str
    path: str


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


def discover_layout(root: Path) -> RepoLayout:
    """Auto-discover doc framework paths under `root`, honoring `.engineering-kit.json` overrides."""
    cfg = _load_config(root)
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
    research_names = _configured_list(cfg, "research_dirs", ("research_repo", "research_repos"))
    research_dirs = tuple(root / name for name in research_names if (root / name).is_dir())
    return RepoLayout(
        root=root,
        backlog=backlog,
        adr_dir=adr_dir,
        prd_dir=prd_dir,
        architecture=architecture,
        research_dirs=research_dirs,
    )


def _rel(root: Path, path: Path | None) -> str | None:
    if path is None:
        return None
    if path.is_relative_to(root):
        return path.relative_to(root).as_posix()
    return path.as_posix()


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in _UNESCAPED_PIPE.split(line)[1:-1]]


def _is_separator_row(cells: Sequence[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells)


def _header_columns(cells: Sequence[str]) -> tuple[int, int, int, bool] | None:
    names = [raw.strip("`* ").lower() for raw in cells]
    id_col = next((i for i, n in enumerate(names) if n in {"id", "#", "milestone", "slice"}), None)
    state_col = next((i for i, n in enumerate(names) if n in {"state", "status"}), None)
    if id_col is None or state_col is None:
        return None
    summary_col = next((i for i in range(len(names)) if i not in {id_col, state_col}), id_col)
    return id_col, summary_col, state_col, names[id_col] == "milestone"


def _clean_item_id(cell: str, *, allow_label: bool = False) -> str | None:
    cleaned = cell.strip("`*~ ")
    match = _ITEM_ID.match(cleaned)
    if match:
        return match.group(1)
    if allow_label and cleaned:
        return cleaned
    return None


def parse_backlog_items(markdown: str) -> list[BacklogItem]:
    """Parse ledger items from markdown tables with ID/Milestone and State/Status columns."""
    items: list[BacklogItem] = []
    cols: tuple[int, int, int, bool] | None = None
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
        detected = _header_columns(cells)
        if detected is not None:
            cols = detected
            continue
        # Row identity needs only the ID and state cells, like find-doc-drift (ADR-0002); a short row has no summary.
        if cols is None or max(cols[0], cols[2]) >= len(cells):
            continue
        item_id = _clean_item_id(cells[cols[0]], allow_label=cols[3])
        if item_id is None:
            continue
        state = cells[cols[2]]
        summary = cells[cols[1]] if cols[1] < len(cells) else ""
        if len(summary) > 240:
            summary = summary[:237].rstrip() + "..."
        norm_state = state.strip("`* ").lower()
        items.append(BacklogItem(
            item_id=item_id,
            summary=summary,
            state=state,
            is_shipped=norm_state.startswith("shipped"),
            is_next="← next" in state,
            line_number=line_no,
            row_bytes=len(line.encode("utf-8")),
        ))
    return items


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


def _git_snapshot(root: Path, commit_limit: int) -> dict[str, object]:
    status_out = _git_output(root, "status", "--short")
    if status_out is None:
        return {"is_repo": False, "dirty": False, "status": [], "recent_commits": []}
    status_lines = [line for line in status_out.splitlines() if line.strip()]
    log_out = _git_output(root, "log", "--oneline", f"-{commit_limit}") or ""
    commits = [line for line in log_out.splitlines() if line.strip()]
    return {
        "is_repo": True,
        "dirty": bool(status_lines),
        "status": status_lines[:30],
        "recent_commits": commits,
    }


def _find_prd_for_item(prd_dir: Path | None, item_id: str) -> Path | None:
    if prd_dir is None or not prd_dir.is_dir():
        return None
    matches = sorted(prd_dir.glob(f"{item_id}-*.md"))
    return matches[0] if matches else None


def _parse_prd_tasks(text: str) -> tuple[int, int, list[str]]:
    total = 0
    done = 0
    remaining: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _TASK_RE.match(line)
        if not match:
            continue
        total += 1
        if match.group(1).lower() == "x":
            done += 1
            continue
        remaining.append(match.group(2))
    return total, done, remaining


def _next_item_payload(layout: RepoLayout, item: BacklogItem) -> tuple[dict[str, object], list[str]]:
    warnings: list[str] = []
    prd_path = _find_prd_for_item(layout.prd_dir, item.item_id)
    prd_text = prd_path.read_text(encoding="utf-8") if prd_path is not None else ""
    combined = f"{item.summary}\n{item.state}\n{prd_text}"
    adrs = sorted(set(_ADR_REF.findall(combined)))
    gaps = sorted(set(_GAP_REF.findall(combined)))
    total, done, remaining = _parse_prd_tasks(prd_text) if prd_path is not None else (0, 0, [])
    if prd_path is None and not re.match(r"^R\d+", item.item_id):
        warnings.append(f"No PRD file found for {item.item_id} under {_rel(layout.root, layout.prd_dir) or 'slices/'}")
    payload: dict[str, object] = {
        "id": item.item_id,
        "summary": item.summary,
        "state": item.state,
        "backlog_line": item.line_number,
        "prd_path": _rel(layout.root, prd_path),
        "total_tasks": total,
        "completed_tasks": done,
        "next_task": remaining[0] if remaining else None,
        "remaining_tasks": remaining[:10],
        "referenced_adrs": adrs,
        "referenced_gaps": gaps,
    }
    return payload, warnings


def _orient_backlog(
    layout: RepoLayout,
    max_row_bytes: int,
) -> tuple[dict[str, object] | None, dict[str, object], list[str]]:
    if layout.backlog is None or not layout.backlog.is_file():
        return None, {"exists": False}, []
    raw_bytes = layout.backlog.read_bytes()
    items = parse_backlog_items(raw_bytes.decode("utf-8"))
    warnings: list[str] = []
    marked = [it for it in items if it.is_next]
    if len(marked) > 1:
        warnings.append(f"Multiple '← next' markers found: {', '.join(it.item_id for it in marked)}")
    next_payload: dict[str, object] | None = None
    if marked:
        if marked[0].is_shipped:
            warnings.append(f"{marked[0].item_id} is shipped but still carries '← next'")
        next_payload, item_warnings = _next_item_payload(layout, marked[0])
        warnings.extend(item_warnings)
    if not marked:
        warnings.append("No row carries '← next' in backlog.md")
    long_rows = sum(1 for it in items if it.row_bytes > max_row_bytes)
    if long_rows:
        warnings.append(f"{long_rows} backlog row(s) exceed {max_row_bytes} bytes")
    stats: dict[str, object] = {
        "exists": True,
        "bytes": len(raw_bytes),
        "approx_tokens": len(raw_bytes) // 4,
        "rows_total": len(items),
        "shipped_count": sum(1 for it in items if it.is_shipped),
        "open_count": sum(1 for it in items if not it.is_shipped),
        "oversized_rows": long_rows,
    }
    return next_payload, stats, warnings


def build_orientation(root: Path, *, commit_limit: int = 10, max_row_bytes: int = 2000) -> dict[str, object]:
    """Assemble a single-call orientation JSON payload for `root`."""
    layout = discover_layout(root)
    if not any((layout.backlog, layout.adr_dir, layout.prd_dir, layout.architecture)):
        raise FileNotFoundError(
            f"{root}: no backlog.md, adr/, slices/prd/, or architecture.md found under docs/ or maintainer/",
        )
    git = _git_snapshot(root, commit_limit)
    warnings: list[str] = []
    if git["dirty"]:
        warnings.append("Working tree has uncommitted changes — inspect before starting new work")
    next_payload, backlog_stats, bl_warnings = _orient_backlog(layout, max_row_bytes)
    warnings.extend(bl_warnings)
    return {
        "layout": {
            "backlog": _rel(root, layout.backlog),
            "adr_dir": _rel(root, layout.adr_dir),
            "prd_dir": _rel(root, layout.prd_dir),
            "architecture": _rel(root, layout.architecture),
            "research_dirs": [_rel(root, d) for d in layout.research_dirs],
        },
        "git": git,
        "next_item": next_payload,
        "backlog_stats": backlog_stats,
        "warnings": warnings,
    }


def _kv_field(line: str, *, strip_quotes: bool) -> tuple[str, str] | None:
    if ":" not in line:
        return None
    key, value = line.split(":", 1)
    cleaned = value.strip().strip("\"'") if strip_quotes else value.strip()
    return key.strip().lower(), cleaned


def _parse_frontmatter_header(lines: Sequence[str]) -> tuple[dict[str, str], int]:
    if not lines or lines[0].strip() != "---":
        return {}, 0
    fields: dict[str, str] = {}
    for idx, raw in enumerate(lines[1:], start=1):
        line = raw.strip()
        if line == "---":
            return fields, idx + 1
        pair = _kv_field(line, strip_quotes=True)
        if pair and pair[0] in {"status", "date"}:
            fields[pair[0]] = pair[1]
    return fields, len(lines)


def _parse_adr_header(lines: Sequence[str]) -> tuple[str, str, str]:
    fields, start = _parse_frontmatter_header(lines)
    title = ""
    for raw in lines[start:]:
        if raw.startswith("## "):
            break
        stripped = raw.strip()
        if stripped.startswith("# ") and not title:
            title = stripped[2:].strip()
            continue
        pair = _kv_field(stripped.lstrip("-* ").replace("**", ""), strip_quotes=False)
        if pair and pair[0] in {"status", "date"}:
            fields.setdefault(pair[0], pair[1])
    return fields.get("status", "unknown"), fields.get("date", "—"), title


def build_adr_index(root: Path, *, query: str = "") -> list[AdrSummary]:
    """Generate a compact, sorted catalog of MADR ADRs under the discovered `adr/` directory."""
    layout = discover_layout(root)
    if layout.adr_dir is None or not layout.adr_dir.is_dir():
        return []
    needle = query.strip().lower()
    entries: list[AdrSummary] = []
    for adr_file in sorted(layout.adr_dir.glob("*.md")):
        if adr_file.name.lower() in {"0000-template.md", "readme.md", "index.md"}:
            continue
        match = _ADR_NUM.match(adr_file.name)
        num = match.group(1) if match else "0000"
        lines = adr_file.read_text(encoding="utf-8").splitlines()
        status, date, title = _parse_adr_header(lines)
        clean_title = re.sub(rf"^ADR-{num}\s*[—:-]\s*", "", title or adr_file.stem).strip()
        summary = AdrSummary(
            id=f"ADR-{num}",
            status=status,
            date=date,
            title=clean_title,
            path=_rel(root, adr_file) or adr_file.name,
        )
        haystack = f"{summary.id} {summary.status} {summary.title} {summary.path}".lower()
        if not needle or needle in haystack:
            entries.append(summary)
    return entries


def format_adr_index_markdown(entries: Sequence[AdrSummary]) -> str:
    """Format ADR entries as a grep-friendly one-line-per-ADR markdown table."""
    lines = ["| ID | Status | Date | Title | File |", "| --- | --- | --- | --- | --- |"]
    for entry in entries:
        lines.append(f"| {entry.id} | {entry.status} | {entry.date} | {entry.title} | `{entry.path}` |")
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Orient a clean agent session in one JSON call, or emit a compact MADR ADR index.",
    )
    parser.add_argument("root", nargs="?", default=".", help="Repository root directory (default: .)")
    parser.add_argument("--commits", type=int, default=10, help="Recent git commits to include (default: 10)")
    parser.add_argument("--adr-index", action="store_true", help="Emit a 1-line-per-ADR catalog instead of orientation")
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Output format for --adr-index (default: json)",
    )
    parser.add_argument("--query", default="", help="Optional case-insensitive filter for --adr-index")
    return parser.parse_args(argv)


def _emit_adr_index(root: Path, *, fmt: str, query: str) -> int:
    entries = build_adr_index(root, query=query)
    if fmt == "markdown":
        print(format_adr_index_markdown(entries))
        return 0
    print(json.dumps([asdict(e) for e in entries], indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    try:
        if args.adr_index:
            return _emit_adr_index(root, fmt=args.format, query=args.query)
        payload = build_orientation(root, commit_limit=args.commits)
        print(json.dumps(payload, indent=2))
        return 0
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
