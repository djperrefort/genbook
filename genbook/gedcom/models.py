"""Domain model dataclasses for representing parsed GEDCOM genealogical data.

This module defines the Python data structures populated by the GEDCOM parser
(`gedcom.parse`).  Together they form an in-memory representation of a
genealogical dataset - individuals, the families that connect them, the
events in their lives, and the sources that document those facts.

The design mirrors the core entity types of the GEDCOM 5.5.1 Lineage-Linked
Form, but uses idiomatic Python dataclasses rather than the tag-based
hierarchy of the file format.

## Data Organization

The top-level container is `FamilyTree`, which holds lists of all `Person`,
`Family`, and `Source` instances.  Relationships between entities are
expressed as direct Python object references (not string pointers as in the
raw GEDCOM file):

- A `Family` points to its parent `Person` instances and child `Person`
  instances directly.
- A `Person` holds `Event`, `Citation`, and `Name` instances as attributes.
- A `Citation` points to a `Source`.
- An `Event` may point to a `Place`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass
class Place:
    """A geographic location associated with an event.

    Corresponds to a GEDCOM `PLAC` value.  The parser de-duplicates
    places so that identical `PLAC` strings share a single instance.
    """

    id: int
    name: str
    place_type: Optional[str] = None
    enclosed_by: Optional[Place] = None

    def full_name(self) -> str:
        """Build a comma-separated name by walking the `enclosed_by` chain.

        Returns:
            The full hierarchical place name, e.g. `"Salt Lake City, Utah, USA"`.
        """

        parts = [self.name]
        p = self.enclosed_by
        while p:
            parts.append(p.name)
            p = p.enclosed_by

        return ", ".join(parts)


@dataclass
class Event:
    """A dateable occurrence in a person's or family's history.

    Represents GEDCOM event sub-records such as `BIRT` (birth), `DEAT`
    (death), `MARR` (marriage), `OCCU` (occupation), `RESI`
    (residence), and others.
    """

    id: int
    event_type: str
    date: Optional[date] = None
    date_end: Optional[date] = None
    date_type: str = "regular"
    description: Optional[str] = None
    place: Optional[Place] = None

    def date_display(self) -> str:
        """Format the event's date(s) as a human-readable string.

        Applies the appropriate prefix (`"Before "`, `"After "`,
        `"About "`) for qualified dates, and joins range endpoints with
        an en-dash.
        """

        if not self.date:
            return ""

        fmt = self.date.strftime("%B %d, %Y")
        prefixes = {"before": "Before ", "after": "After ", "about": "About "}
        prefix = prefixes.get(self.date_type, "")
        if self.date_type == "range" and self.date_end:
            return f"{fmt} – {self.date_end.strftime('%B %d, %Y')}"

        return f"{prefix}{fmt}"


@dataclass
class Name:
    """A structured personal name with individual components.

    Corresponds to a GEDCOM `NAME` sub-structure on an `INDI` record.
    The components are drawn from the standard sub-tags: `GIVN` (given
    name), `SURN` (surname), `NPFX` (name prefix such as "Dr."),
    `NSFX` (name suffix such as "Jr."), and `SPFX` (surname prefix
    such as "van", which the parser prepends to the surname).
    """

    id: int
    given_name: Optional[str] = None
    surname: Optional[str] = None
    suffix: Optional[str] = None
    prefix: Optional[str] = None

    def full_name(self) -> str:
        """Assemble the complete display name from available components.

        Components are joined with spaces in the order: prefix, given name,
        surname, suffix.  Returns `"Unknown"` if no components are set.
        """

        parts = []
        if self.prefix:
            parts.append(self.prefix)

        if self.given_name:
            parts.append(self.given_name)

        if self.surname:
            parts.append(self.surname)

        if self.suffix:
            parts.append(self.suffix)

        return " ".join(parts) or "Unknown"

    def formal_name(self) -> str:
        """Return the name in `"Surname, Given"` format."""

        last = self.surname or "Unknown"
        first = self.given_name or "Unknown"
        return f"{last}, {first}"


@dataclass
class Source:
    """A bibliographic record describing a source of genealogical information.

    Corresponds to a top-level GEDCOM `SOUR` record.  Sources are
    referenced by `Citation` instances attached to individuals or events.
    """

    id: int
    title: str
    author: Optional[str] = None
    pubinfo: Optional[str] = None


@dataclass
class Citation:
    """A reference from a person or event to a `Source`.

    Corresponds to a GEDCOM `SOUR` pointer tag appearing as a sub-record
    on an `INDI` or event node.  The pointer is resolved during parsing
    into a direct object reference to a `Source`.
    """

    id: int
    source: Source
    page_or_reference: Optional[str] = None
    confidence: int = 1  # 0=low, 1=regular, 2=high


@dataclass
class Media:
    """A multimedia file reference associated with a person.

    Corresponds to a GEDCOM `OBJE` (object) link.
    """

    id: int
    path: str
    date: Optional[date] = None
    description: Optional[str] = None


@dataclass
class Person:
    """A single individual in the genealogical dataset.

    Corresponds to a top-level GEDCOM `INDI` record.  The parser populates
    this with the individual's name(s), sex, life events, and source
    citations.  Family relationships are expressed indirectly through
    `Family` instances that reference persons as parents or children.
    """

    id: int
    sex: Optional[int] = None  # 0=female, 1=male, 2=other
    primary_name: Optional[Name] = None
    birth: Optional[Event] = None
    death: Optional[Event] = None
    biography: Optional[str] = None
    photo: Optional[str] = None
    media: list[Media] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        """The individual's display name, or `"Unknown"`."""

        return self.primary_name.full_name() if self.primary_name else "Unknown"

    @property
    def surname(self) -> str:
        """The individual's surname, or `"Unknown"`."""

        return self.primary_name.surname if self.primary_name and self.primary_name.surname else "Unknown"

    @property
    def birth_year(self) -> Optional[int]:
        """Year of birth, or `None` if unknown."""

        return self.birth.date.year if self.birth and self.birth.date else None

    @property
    def death_year(self) -> Optional[int]:
        """Year of death, or `None` if unknown."""

        return self.death.date.year if self.death and self.death.date else None

    @property
    def lifespan(self) -> str:
        """Compact lifespan string such as `"1920–1995"`, or `""` if both dates are unknown."""

        b = str(self.birth_year) if self.birth_year else "?"
        d = str(self.death_year) if self.death_year else "?"
        if b == "?" and d == "?":
            return ""

        return f"{b}–{d}"

    @property
    def sex_display(self) -> str:
        """Human-readable sex label: `"Female"`, `"Male"`, `"Other"`, or `"Unknown"`."""

        return {0: "Female", 1: "Male", 2: "Other"}.get(self.sex, "Unknown")


@dataclass
class Family:
    """A family unit linking individuals as parents and children.

    Corresponds to a top-level GEDCOM `FAM` record.  In GEDCOM's
    lineage-linked model, the family record is the sole mechanism for
    expressing parent–child and partnership relationships.  The two
    parent slots (historically `HUSB` and `WIFE`) may hold any
    individual regardless of sex. These values are exposed here as
    `parent1` and `parent2` respectively.
    """

    id: int
    parent1: Optional[Person] = None
    parent2: Optional[Person] = None
    children: list[Person] = field(default_factory=list)
    marriage: Optional[Event] = None

    @property
    def family_name(self) -> str:
        """A display name derived from the parents' surnames."""

        p1 = self.parent1.surname if self.parent1 else "Unknown"
        p2 = self.parent2.surname if self.parent2 else None
        if p2 and p2 != p1:
            return f"{p1}–{p2}"

        return p1


@dataclass
class FamilyTree:
    """Top-level container for an entire parsed genealogical dataset."""

    id: int
    tree_name: str
    people: list[Person] = field(default_factory=list)
    families: list[Family] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
