"""Typed section definitions for structuring a genealogy book.

This module defines the concrete section types that make up a book's layout.
Each section is a dataclass that pairs a Jinja2 template name with a
``get_context()`` method supplying the template's rendering data.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

from genbook.gedcom.models import Family, Person, Source

if TYPE_CHECKING:
    from genbook.book.plan import BookPlan


def _strip(ref: str) -> str:
    """Remove surrounding whitespace and @ signs from an xref string."""

    return ref.strip().strip("@")


class Section(ABC):
    """Base class for all book sections.

    Subclasses must define `template` and implement `context()`.
    """

    @property
    @abstractmethod
    def _template(self) -> str:
        """File name for the HTML template rendered by this section."""

    @abstractmethod
    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template.

        The `plan` argument is used by sections that derive content from
        the broader book layout rather than from their own attributes
        (table of contents, indices, etc.).

        Args:
            plan: The parent `BookPlan` used to assemble sections into a single document.
        """

    def get_template_name(self) -> str:
        """Return the file name for the HTML template rendered by this section."""

        return self._template


@dataclass
class Cover(Section):
    """Title page showing the tree name, an optional subtitle, and date range."""

    _template = "cover.html"

    subtitle: Optional[str] = None
    date_range: Optional[str] = None

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {"tree": plan.tree, "subtitle": self.subtitle, "date_range": self.date_range}


@dataclass
class Frontmatter(Section):
    """Introductory matter such as dedication, author credit, and colophon."""

    _template = "frontmatter.html"

    dedication: Optional[str] = None
    author: Optional[str] = None
    year: int = 2025
    description: Optional[str] = None
    colophon: Optional[str] = None

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {
            "tree": plan.tree, "year": self.year, "author": self.author,
            "dedication": self.dedication, "description": self.description,
            "colophon": self.colophon,
        }


@dataclass
class TOC(Section):
    """Auto-generated table of contents built from all `Chapter` sections."""

    _template = "toc.html"

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {"chapters": [s for s in plan.sections if isinstance(s, Chapter)]}


@dataclass
class Chapter(Section):
    """A content chapter grouping families, individuals, and narrative text."""

    _template = "chapter.html"

    title: str = ""
    subtitle: Optional[str] = None
    narrative: Optional[str] = None
    families: list[Family] = field(default_factory=list)
    people: list[Person] = field(default_factory=list)
    tree_chart: Optional[str] = None

    @property
    def chapter_num(self) -> int:
        """The 1-based chapter number, assigned by ``BookPlan.build()``."""

        return getattr(self, "_chapter_num", 0)

    @chapter_num.setter
    def chapter_num(self, v: int) -> None:
        """Set the chapter number."""

        self._chapter_num = v

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {"chapter": self, "chapter_num": self.chapter_num, "tree_chart": self.tree_chart}


@dataclass
class SourcesPage(Section):
    """Bibliography section listing sources cited in the book."""

    _template = "sources.html"

    introduction: Optional[str] = None
    sources: Optional[list[Source]] = None

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {
            "sources": self.sources if self.sources is not None else plan.tree.sources,
            "introduction": self.introduction,
        }


@dataclass
class Index(Section):
    """Auto-generated alphabetical index of all individuals in the book."""

    _template = "index.html"

    def get_context(self, plan: BookPlan) -> dict:
        """Return context data injected into the rendered HTML template."""

        return {"index_entries": plan.index_entries()}
