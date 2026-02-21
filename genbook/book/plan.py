"""Ordered, finalized layout of a genealogy book.

Overview
--------
A `BookPlan` pairs a parsed `FamilyTree` with an author-defined list of
`Section` instances that describe the book's structure.  Sections are
loaded from a YAML configuration file, where GEDCOM cross-references are
resolved against a `ParseResult` to produce fully populated model objects.

Calling ``build()`` finalizes the plan by resolving internal information,
including sequential chapter numbers, TOC content, and index information.
The completed plan can then be rendered to a single HTML document via the
``render()`` or ``render_to_file()`` methods.

Template and static asset paths
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Templates are bundled inside the ``book/`` package directory and resolved
automatically via ``TEMPLATE_DIR``.  Static assets (CSS, images) live in
a sibling ``static/`` directory and are copied into the output folder by
``render_to_file()`` so the generated HTML can reference them with a
relative path.
"""

from __future__ import annotations

import shutil
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from genbook.book.sections import _strip, Chapter, Cover, Frontmatter, Index, Section, SourcesPage, TOC
from genbook.gedcom.models import FamilyTree, Person
from genbook.gedcom.parse import ParseResult

_PKG_DIR = Path(__file__).parent
TEMPLATE_DIR = _PKG_DIR / "templates"
STATIC_DIR = _PKG_DIR / "static"


@dataclass
class BookPlan:
    """An ordered, fully specified book layout.

    Attributes:
        tree: The parsed FamilyTree providing the genealogical data.
        sections: Author-defined list of Section instances.
    """

    tree: FamilyTree
    sections: list[Section] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: str, tree: FamilyTree, result: ParseResult) -> BookPlan:
        """Load a book plan from a YAML file.

        Args:
            path: Path to the YAML book plan file.
            tree: The parsed FamilyTree.
            result: The ParseResult for xref resolution.

        Returns:
            A BookPlan ready for ``build()``.
        """

        with Path(path).open() as f:
            file_content = yaml.safe_load(f)

        section_configs = file_content.get("sections", [])
        sections = [cls.build_section(entry, result) for entry in section_configs]
        return cls(tree=tree, sections=sections)

    # ------------------------------------------------------------------
    #  Compilation
    # ------------------------------------------------------------------

    @staticmethod
    def build_section(config: dict, result: ParseResult) -> Section:
        """Convert a single YAML section dict into a typed `Section` instance.

        Each dict in the YAML ``sections`` list must contain a ``type``
        key identifying the section kind (``"cover"``, ``"frontmatter"``,
        ``"chapter"``, ``"sources"``).  GEDCOM cross-references found in
        the config are resolved against the xref lookup dicts on `result`.

        Args:
            config: A single entry from the parsed YAML ``sections``
                list.  Must contain a ``type`` key.
            result: The ``ParseResult`` whose xref dicts are used to
                resolve GEDCOM references to model objects.

        Returns:
            A ``Section`` subclass instance.

        Raises:
            ValueError: If ``type`` is missing or unrecognized.
            KeyError: If an xref string cannot be resolved.
        """

        stype = config.get("type")
        if not stype:
            raise ValueError("Section config missing value `type`")

        if stype == "cover":
            return Cover(subtitle=config.get("subtitle"), date_range=config.get("date_range"))

        if stype == "frontmatter":
            return Frontmatter(
                dedication=config.get("dedication"), author=config.get("author"),
                year=config.get("year", 2025), description=config.get("description"),
                colophon=config.get("colophon"),
            )

        if stype == "chapter":
            families = [result.family_xrefs[_strip(r)] for r in config["families"]] if "families" in config else []
            people = [result.person_xrefs[_strip(r)] for r in config["people"]] if "people" in config else []
            return Chapter(
                title=config.get("title", ""), subtitle=config.get("subtitle"),
                narrative=config.get("narrative"), families=families, people=people,
                tree_chart=config.get("tree_chart"),
            )

        if stype == "sources":
            sources = [result.source_xrefs[_strip(r)] for r in config["sources"]] if "sources" in config else None
            return SourcesPage(introduction=config.get("introduction"), sources=sources)

        raise ValueError(f"Unknown section type: {stype}")

    def build(self) -> BookPlan:
        """Finalize the plan: number chapters, insert TOC and Index.

        Mutates ``self.sections`` in place.

        Returns:
            self, for chaining.
        """

        ch_num = 1
        for s in self.sections:
            if isinstance(s, Chapter):
                s.chapter_num = ch_num
                ch_num += 1

        toc_pos = 0
        for i, s in enumerate(self.sections):
            if isinstance(s, (Cover, Frontmatter)):
                toc_pos = i + 1
        self.sections.insert(toc_pos, TOC())

        self.sections.append(Index())
        return self

    # ------------------------------------------------------------------
    #  Derived data
    # ------------------------------------------------------------------

    def index_entries(self) -> OrderedDict[str, list[Person]]:
        """Build an alphabetical index grouped by surname initial.

        Collects every person across all chapters (deduplicated, in
        first-appearance order), groups them by the first letter of
        their surname, and sorts each group by surname then given name.
        """

        seen: set[int] = set()
        by_letter: dict[str, list[Person]] = {}

        for s in self.sections:
            if not isinstance(s, Chapter):
                continue
            for p in s.people:
                if p.id in seen:
                    continue
                seen.add(p.id)
                letter = (
                    p.surname[0].upper()
                    if p.surname and p.surname != "Unknown"
                    else "?"
                )
                by_letter.setdefault(letter, []).append(p)

        for letter in by_letter:
            by_letter[letter].sort(
                key=lambda p: (
                    p.surname or "",
                    p.primary_name.given_name or "" if p.primary_name else "",
                )
            )

        return OrderedDict((k, by_letter[k]) for k in sorted(by_letter))

    # ------------------------------------------------------------------
    #  Rendering
    # ------------------------------------------------------------------

    def render(self, static_path: str = "static") -> str:
        """Render the entire book to a complete HTML document.

        Each section is rendered in order, concatenated, and wrapped in
        ``base.html``.  Templates are loaded from the package's bundled
        ``templates/`` directory.

        Args:
            static_path: Relative path from the output HTML to static
                assets, written into the document's stylesheet links.

        Returns:
            A complete HTML document as a string.
        """

        env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=select_autoescape(["html"]),
        )

        fragments = []
        for section in self.sections:
            tmpl = env.get_template(section.get_template_name())
            fragments.append(tmpl.render(**section.get_context(self)))

        base = env.get_template("base.html")
        return base.render(
            tree=self.tree,
            static_path=static_path,
            content="\n".join(fragments),
        )

    def render_to_file(self, output_path: str) -> None:
        """Render the book and write it to a file.

        Static assets are copied into a ``static/`` directory alongside
        the output file so that the HTML can reference them with a
        relative path.

        Args:
            output_path: Filesystem path for the output HTML file.
        """

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        static_dest = out.parent / "static"
        if static_dest.exists():
            shutil.rmtree(static_dest)
        shutil.copytree(str(STATIC_DIR), str(static_dest))

        html = self.render(static_path="static")
        out.write_text(html, encoding="utf-8")
