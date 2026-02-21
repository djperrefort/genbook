"""CLI entry point for the gedcom book generator."""

from __future__ import annotations

import argparse
import importlib.metadata
import sys
from pathlib import Path

from genbook.book import BookPlan
from genbook.gedcom.parse import GedcomParser

VERSION = importlib.metadata.distribution("genbook").metadata["version"]


def cmd_build(args: argparse.Namespace) -> int:
    """Parse GEDCOM, load YAML plan, render to HTML.

    Args:
        args: Parsed CLI arguments containing ``gedcom``, ``plan``,
            ``output``, and ``tree_name``.

    Returns:
        Exit code: 0 on success, 1 if required files are missing.
    """

    ged_path = Path(args.gedcom)
    yaml_path = Path(args.plan)
    output_path = Path(args.output)

    for label, p in [("GEDCOM file", ged_path), ("Book plan", yaml_path)]:
        if not p.exists():
            print(f"Error: {label} not found: {p}", file=sys.stderr)
            return 1

    print(f"Parsing {ged_path.name}...")
    result = GedcomParser.from_file(
        str(ged_path),
        tree_name=args.tree_name or ged_path.stem.replace("_", " ").title(),
    )
    print(result.summary())

    if result.warnings:
        for w in result.warnings:
            print(f"  WARNING: {w}", file=sys.stderr)

    print(f"Loading plan from {yaml_path.name}...")
    plan = BookPlan.from_yaml(str(yaml_path), result.tree, result)

    plan.build()
    plan.render_to_file(str(output_path))
    print(f"Written to {output_path}")

    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    """Parse a GEDCOM file and list all xrefs for use in book plans.

    Args:
        args: Parsed CLI arguments containing ``gedcom``.

    Returns:
        Exit code: 0 on success, 1 if the GEDCOM file is not found.
    """

    ged_path = Path(args.gedcom)
    if not ged_path.exists():
        print(f"Error: GEDCOM file not found: {ged_path}", file=sys.stderr)
        return 1

    result = GedcomParser.from_file(str(ged_path))

    print("Individuals")
    print("-" * 60)
    for xref, person in sorted(result.person_xrefs.items()):
        lifespan = f"  ({person.lifespan})" if person.lifespan else ""
        print(f"  @{xref}@  {person.full_name}{lifespan}")

    print(f"\nFamilies")
    print("-" * 60)
    for xref, fam in sorted(result.family_xrefs.items()):
        p1 = fam.parent1.full_name if fam.parent1 else "?"
        p2 = fam.parent2.full_name if fam.parent2 else "?"
        n_children = len(fam.children)
        marriage = ""

        if fam.marriage and fam.marriage.date:
            marriage = f"  m. {fam.marriage.date.year}"

        print(f"  @{xref}@  {p1} & {p2}{marriage}  ({n_children} children)")

    print(f"\nSources")
    print("-" * 60)
    for xref, src in sorted(result.source_xrefs.items()):
        print(f"  @{xref}@  {src.title}")

    print(f"\n{result.summary()}")

    return 0


def create_parser() -> argparse.ArgumentParser:
    """Build and return the top-level argument parser.

    Returns:
        A configured ``ArgumentParser`` with ``build`` and ``inspect``
        subcommands.
    """

    parser = argparse.ArgumentParser(prog="gedcom", description="GEDCOM genealogy book generator")
    parser.add_argument('--version', action='version', version=VERSION)
    parser.add_argument("--debug", action="store_true", help="enable console logging")

    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Build an HTML book from a GEDCOM file and YAML book plan")
    build.add_argument("gedcom", help="Path to the .ged file")
    build.add_argument("plan", help="Path to the YAML book plan")
    build.add_argument("-o", "--output", default="output/book.html", help="Output HTML path")
    build.add_argument("-n", "--tree-name", default=None, help="Display name for the family tree")
    build.set_defaults(func=cmd_build)

    p_inspect = subparsers.add_parser("inspect", help="List all xrefs in a GEDCOM file (useful for writing book plans)")
    p_inspect.add_argument("gedcom", help="Path to the .ged file")
    p_inspect.set_defaults(func=cmd_inspect)

    return parser
