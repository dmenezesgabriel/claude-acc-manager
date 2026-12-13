#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["jinja2==3.1.6"]
# [tool.uv]
# exclude-newer = "2026-11-01T00:00:00Z"
# ///
"""Deterministic, non-destructive Day-0 scaffolder for the MADR + arc42 + vertical-slice framework.

Renders readable Jinja2 templates from `assets/templates/` (with optional `--template-dir` overrides
layered ahead via `ChoiceLoader` and `StrictUndefined`) to scaffold `backlog.md`, MADR 4.0 ADRs
(`0000-template.md`, `0001`), arc42 `architecture.md` (single or `--split-arc42`), `slices/_TEMPLATE.md`,
`research/gaps.md`, and optional `research/feature-census.md`.

Run via `uv run scripts/init_doc_framework.py <repo-root> ...`. Never overwrites existing files
unless `--force` is passed. Emits one JSON report on stdout; errors go to stderr. Exit 0 ok, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_DEFAULT_TEMPLATE_DIR = _SCRIPT_DIR.parent / "assets" / "templates"


class MissingJinja2(RuntimeError):
    """jinja2 is not importable in this interpreter."""


@dataclass(frozen=True)
class LayoutPaths:
    layout: str
    planning_root_rel: str
    backlog_rel: str
    adr_dir_rel: str
    arch_rel: str
    arch_dir_rel: str
    prd_dir_rel: str
    research_dir_rel: str

    def template_context(
        self,
        project: str,
        date: str,
        *,
        with_research: bool,
        split_arc42: bool,
    ) -> dict[str, object]:
        adr_link = _rel_link(self.backlog_rel, self.adr_dir_rel)
        gaps_rel = f"{self.research_dir_rel}/gaps.md"
        census_rel = f"{self.research_dir_rel}/feature-census.md"
        return {
            "project": project,
            "date": date,
            "layout": self.layout,
            "with_research": with_research,
            "split_arc42": split_arc42,
            "planning_root_rel": self.planning_root_rel,
            "backlog_rel": self.backlog_rel,
            "adr_dir_rel": self.adr_dir_rel,
            "arch_rel": self.arch_rel,
            "prd_dir_rel": self.prd_dir_rel,
            "research_dir_rel": self.research_dir_rel,
            "gaps_rel": gaps_rel,
            "adr_link": adr_link,
            "arch_adr_link": _rel_link(self.arch_rel, self.adr_dir_rel),
            "arch_link": _rel_link(self.backlog_rel, self.arch_rel),
            "tmpl_link": _rel_link(self.backlog_rel, f"{self.prd_dir_rel}/_TEMPLATE.md"),
            "gaps_link": _rel_link(self.backlog_rel, gaps_rel),
            "census_link": _rel_link(self.backlog_rel, census_rel),
            "adr0001_link": f"{adr_link}/0001-split-durable-decisions-from-ephemeral-build-evidence.md",
        }

    def template_plan(self, *, with_research: bool, split_arc42: bool) -> list[tuple[str, str]]:
        plan: list[tuple[str, str]] = [
            (self.backlog_rel, "backlog.md.j2"),
            (f"{self.adr_dir_rel}/0000-template.md", "adr-0000-template.md.j2"),
            (f"{self.adr_dir_rel}/0001-split-durable-decisions-from-ephemeral-build-evidence.md", "adr-0001-lifetime.md.j2"),
            (self.arch_rel, "architecture.md.j2"),
            (f"{self.prd_dir_rel}/_TEMPLATE.md", "slice-prd-template.md.j2"),
            (f"{self.research_dir_rel}/gaps.md", "gaps.md.j2"),
        ]
        if split_arc42:
            plan.extend([
                (f"{self.arch_dir_rel}/building-blocks.md", "architecture-building-blocks.md.j2"),
                (f"{self.arch_dir_rel}/runtime-views.md", "architecture-runtime-views.md.j2"),
                (f"{self.arch_dir_rel}/cross-cutting.md", "architecture-cross-cutting.md.j2"),
            ])
        if with_research:
            plan.append((f"{self.research_dir_rel}/feature-census.md", "feature-census.md.j2"))
        return plan


@dataclass(frozen=True)
class InitResult:
    layout: str
    project: str
    dry_run: bool
    created: list[str]
    skipped: list[str]
    overwritten: list[str]


def _auto_layout(root: Path) -> str:
    if (root / "docs" / "backlog.md").is_file():
        return "docs"
    if (root / "docs" / "adr").is_dir() and (root / "maintainer").is_dir():
        return "split"
    return "maintainer"


def detect_layout(root: Path, requested: str) -> LayoutPaths:
    """Resolve `maintainer|split|docs|auto` to concrete relative paths without requiring config.

    Default (`maintainer`) keeps the entire framework self-contained under `maintainer/` so
    user-facing documentation sites (`docs/` for MkDocs, VitePress, Docusaurus, Starlight)
    never collide with backlogs, PRDs, ADRs, or research ledgers.
    """
    chosen = _auto_layout(root) if requested == "auto" else requested
    if chosen == "maintainer":
        return LayoutPaths(
            layout="maintainer",
            planning_root_rel="maintainer",
            backlog_rel="maintainer/backlog.md",
            adr_dir_rel="maintainer/adr",
            arch_rel="maintainer/architecture.md",
            arch_dir_rel="maintainer/architecture",
            prd_dir_rel="maintainer/slices",
            research_dir_rel="maintainer/research",
        )
    if chosen == "split":
        return LayoutPaths(
            layout="split",
            planning_root_rel="maintainer",
            backlog_rel="maintainer/backlog.md",
            adr_dir_rel="docs/adr",
            arch_rel="docs/architecture.md",
            arch_dir_rel="docs/architecture",
            prd_dir_rel="maintainer/slices",
            research_dir_rel="maintainer/research",
        )
    if chosen == "docs":
        return LayoutPaths(
            layout="docs",
            planning_root_rel="docs",
            backlog_rel="docs/backlog.md",
            adr_dir_rel="docs/adr",
            arch_rel="docs/architecture.md",
            arch_dir_rel="docs/architecture",
            prd_dir_rel="docs/slices",
            research_dir_rel="docs/research",
        )
    raise ValueError(f"unsupported layout {requested!r}; expected maintainer, split, docs, or auto")


def _rel_link(from_file: str, to_path: str) -> str:
    from_parts = Path(from_file).parent.parts
    to_parts = Path(to_path).parts
    shared = 0
    for left, right in zip(from_parts, to_parts, strict=False):
        if left != right:
            break
        shared += 1
    up = ("..",) * (len(from_parts) - shared)
    return "/".join((*up, *to_parts[shared:]))


def _render_templates(
    plan: Sequence[tuple[str, str]],
    context: dict[str, object],
    *,
    template_dir: Path | None,
) -> dict[str, str]:
    try:
        from jinja2 import ChoiceLoader, Environment, FileSystemLoader, StrictUndefined, select_autoescape
    except ImportError as exc:
        raise MissingJinja2("jinja2 is required; run via `uv run scripts/init_doc_framework.py`") from exc

    loaders: list[FileSystemLoader] = []
    if template_dir is not None:
        if not template_dir.is_dir():
            raise ValueError(f"--template-dir {template_dir} is not a directory")
        loaders.append(FileSystemLoader(str(template_dir)))
    loaders.append(FileSystemLoader(str(_DEFAULT_TEMPLATE_DIR)))

    env = Environment(
        loader=ChoiceLoader(loaders),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=select_autoescape(enabled_extensions=(), default=False),
    )
    rendered: dict[str, str] = {}
    for target_rel, tmpl_name in plan:
        # architecture.md.j2 expects `adr_link` relative to architecture.md rather than backlog.md.
        file_ctx = dict(context)
        if tmpl_name == "architecture.md.j2":
            file_ctx["adr_link"] = context["arch_adr_link"]
        rendered[target_rel] = env.get_template(tmpl_name).render(**file_ctx)
    return rendered


def scaffold_repository(
    root: Path,
    *,
    layout: str = "maintainer",
    project: str | None = None,
    date: str | None = None,
    with_research: bool = False,
    split_arc42: bool = False,
    template_dir: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> InitResult:
    """Create starter MADR + arc42 + backlog + gaps + slice-PRD files under `root` non-destructively."""
    paths = detect_layout(root, layout)
    project_name = project.strip() if project and project.strip() else root.name
    adr_date = date.strip() if date and date.strip() else datetime.date.today().isoformat()
    context = paths.template_context(project_name, adr_date, with_research=with_research, split_arc42=split_arc42)
    plan = paths.template_plan(with_research=with_research, split_arc42=split_arc42)
    files = _render_templates(plan, context, template_dir=template_dir)

    created: list[str] = []
    skipped: list[str] = []
    overwritten: list[str] = []
    for rel, content in files.items():
        target = root / rel
        existed = target.exists()
        if existed and not force:
            skipped.append(rel)
            continue
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        if existed:
            overwritten.append(rel)
            continue
        created.append(rel)

    return InitResult(
        layout=paths.layout,
        project=project_name,
        dry_run=dry_run,
        created=created,
        skipped=skipped,
        overwritten=overwritten,
    )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scaffold MADR + arc42 + vertical-slice backlog, gaps ledger, and PRD templates via Jinja2.",
    )
    parser.add_argument("root", nargs="?", default=".", help="Repository root directory (default: .)")
    parser.add_argument(
        "--layout",
        choices=("maintainer", "split", "docs", "auto"),
        default="maintainer",
        help="Layout: self-contained maintainer/ (default), split maintainer/+docs/, docs/, or auto",
    )
    parser.add_argument("--project", default=None, help="Project display name (default: directory name)")
    parser.add_argument("--date", default=None, help="ISO date YYYY-MM-DD for ADR-0001 (default: today)")
    parser.add_argument(
        "--with-research-repos",
        action="store_true",
        help="Include reference-repo census and PRD inventory sections",
    )
    parser.add_argument(
        "--split-arc42",
        action="store_true",
        help="Split arc42 sections 5, 6, and 8/12 into architecture/{building-blocks,runtime-views,cross-cutting}.md",
    )
    parser.add_argument(
        "--template-dir",
        type=Path,
        default=None,
        help="Optional directory of custom *.md.j2 templates overriding built-in assets/templates/",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report planned files without writing")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files (default: skip existing)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    try:
        result = scaffold_repository(
            root,
            layout=args.layout,
            project=args.project,
            date=args.date,
            with_research=args.with_research_repos,
            split_arc42=args.split_arc42,
            template_dir=args.template_dir,
            dry_run=args.dry_run,
            force=args.force,
        )
    except (ValueError, MissingJinja2) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
