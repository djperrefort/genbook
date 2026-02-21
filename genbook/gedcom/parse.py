"""GEDCOM 5.5.1 parser - converts raw GEDCOM text into structured Python models.

GEDCOM (GEnealogical Data COMmunication) is a plain-text file format and the
de facto standard for exchanging genealogical data between software systems.
It was developed by the Family History Department of The Church of Jesus Christ
of Latter-day Saints and is used by virtually every major genealogy application.
This module targets the **5.5.1** release of the specification (finalised
15 November 2019), which remains the most widely supported version in
practice.

## GEDCOM line syntax

A GEDCOM file is a sequence of **lines**, each with the form::

    LEVEL [XREF] TAG [VALUE]

*Level* is a non-negative integer that encodes hierarchy (like indentation in
an outline).  *Xref* is an optional cross-reference identifier enclosed in
`@` signs (e.g. `@I1@`) that gives the record a unique label so other
records can point to it.  *Tag* is a short mnemonic that identifies the kind
of data on the line.  *Value* is the optional payload.

Example::

    0 @I1@ INDI
    1 NAME John /Smith/
    2 GIVN John
    2 SURN Smith
    1 SEX M
    1 BIRT
    2 DATE 6 AUG 1993
    2 PLAC Salt Lake City, Utah, USA

## Hierarchy and nesting

Lines are **not** physically nested - hierarchy is expressed purely through the
level number.  A line at level *L* is subordinate to the nearest preceding line
at level *L - 1*.  The level may increase by at most 1 between consecutive
lines.  A level-0 line always starts a new **top-level record**.

For example, the `DATE` and `PLAC` lines above (level 2) are subordinate
to the `BIRT` line (level 1), which is itself subordinate to the `INDI`
record (level 0).  The meaning of a tag therefore depends on its hierarchical
context: a `DATE` under `BIRT` is a birth date, while a `DATE` under
`DEAT` is a death date.

Long text values that exceed the 255-character line limit are split across
continuation lines using the `CONC` (concatenate without line break) and
`CONT` (concatenate with line break) tags.

## Top-level record types

The Lineage-Linked GEDCOM Form defines several top-level record types.  This
parser handles the three that carry the core genealogical content:

`INDI` - Individual record
    Represents a single person.  Contains one or more `NAME` sub-structures,
    a `SEX` tag, and event sub-records such as `BIRT` (birth), `DEAT`
    (death), `OCCU` (occupation), `RESI` (residence), `EDUC`
    (education), and others.  Each event may carry `DATE` and `PLAC`
    sub-tags.  Source citations (`SOUR` pointers) may appear at the
    individual level to document the evidence for this person.

`FAM` - Family record
    Represents a family unit.  Links to individuals via `HUSB` (partner 1),
    `WIFE` (partner 2), and `CHIL` (child) pointer tags, whose values are
    xrefs pointing to `INDI` records.  May contain family events such as
    `MARR` (marriage) with their own `DATE` and `PLAC` sub-tags.

`SOUR` - Source record
    A bibliographic description of a source of information (a book, document,
    website, etc.).  Contains `TITL` (title), `AUTH` (author), and `PUBL`
    (publication info) sub-tags.  Individual records reference sources through
    `SOUR` pointer tags that resolve to these records.

Other top-level record types (`NOTE`, `OBJE`, `REPO`, `SUBM`) are
recognised but not fully processed; their presence is logged so users are
aware of data that was skipped.

## Cross-references (xrefs)

Records are linked to one another through **cross-reference identifiers**
(xrefs).  A record's xref is declared on its level-0 line (e.g.
`0 @I1@ INDI`) and can be referenced from elsewhere by using that same
identifier as a pointer value (e.g. `1 HUSB @I1@`).  The parser resolves
these pointers during processing to produce direct Python object references.

## Date formats

GEDCOM dates use a distinctive format with three-letter English month
abbreviations::

    6 AUG 1993         - exact date
    AUG 1993           - month and year only (day unknown)
    1993               - year only
    ABT 1940           - approximate ("about")
    BEF 15 MAR 1904    - before a date
    AFT 1960           - after a date
    BET 1940 AND 1945  - range between two dates
    FROM 1946 TO 1949  - span from one date to another

Partial dates (year-only or month-and-year) are normalised to the first day
of the unspecified period (e.g. `1993` becomes 1 January 1993).

## Parsing pipeline

Parsing proceeds in two phases:

**Phase 1 - Text to node tree** (stateless):
    Raw GEDCOM lines are tokenised by `GedcomParser._parse_lines` into flat
    dicts, then assembled into a nested tree by `GedcomParser.build_tree`
    using the level numbers to reconstruct hierarchy.

**Phase 2 - Node tree to models** (stateful, three ordered passes):
    The node tree is walked in dependency order so that forward references
    can be resolved:

    1. **Sources** - `SOUR` records are parsed first because citations on
       individuals reference them by xref.
    2. **Individuals** - `INDI` records produce `Person` instances with
       attached `Name`, `Event`, and `Citation` objects.  Persons are indexed
       by xref so that family linking can resolve them.
    3. **Families** - `FAM` records resolve `HUSB`, `WIFE`, and `CHIL`
       xrefs against the person index and optionally attach a marriage
       `Event`.

    Places are de-duplicated via a string-keyed cache so that identical
    `PLAC` values share a single `Place` instance.

## Quick start

File parsing is handled by the `GedcomParser` class.

```python
    from gedcom.parse import GedcomParser

    # Full control:
    result = GedcomParser.from_file("family.ged", tree_name="Smith Family")
    print(result.summary())           # "Parsed 42 persons, 18 families, ..."
    tree = result.tree                # FamilyTree instance

    # Xref lookups for book assembly:
    person = result.person_xrefs["I1"]
    family = result.family_xrefs["F1"]
    source = result.source_xrefs["S1"]
```
"""

from __future__ import annotations

import io
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import count
from typing import IO

from genbook.gedcom.models import Citation, Event, Family, FamilyTree, Name, Person, Place, Source

logger = logging.getLogger(__name__)

# Pattern for tokenising a single GEDCOM line.
#
# Captures four groups:
#
# 1. Level number: one or two digits.
# 2. Xref (optional): an `@`-delimited identifier with a trailing space, such as `@I1@ `.
# 3. Tag: an alphanumeric mnemonic (e.g. `INDI`, `NAME`, `DATE`).
# 4. Value (optional): the remainder of the line after the tag.
LINE_RE = re.compile(r'^(\d+)\s+(@\S+@\s+)?(\S+)\s?(.*)$')

# Map of GEDCOM three-letter month abbreviations to month numbers.
MONTHS = {
    'JAN': 1,
    'FEB': 2,
    'MAR': 3,
    'APR': 4,
    'MAY': 5,
    'JUN': 6,
    'JUL': 7,
    'AUG': 8,
    'SEP': 9,
    'OCT': 10,
    'NOV': 11,
    'DEC': 12,
}

# Map of GEDCOM date qualifier prefixes to internal date-type codes.
DATE_TYPE_MAP = {
    'BEF': 1,  # Before
    'AFT': 2,  # After
    'ABT': 3,  # About
    'EST': 3,  # Estimated
    'CAL': 3,
}

# Map of GEDCOM `SEX` tag values to integer codes used in `Person.sex`.
SEX_MAP = {
    'M': 1,  # Male
    'F': 0,  # Female
    'U': 2,  # Unknown
    'X': 2,  # Other
}

# GEDCOM tags for individual-level life events beyond birth and death.
INDIVIDUAL_EVENT_TAGS = (
    'OCCU',  # Occupation
    'RESI',  # Residence
    'EDUC',  # Education
    'IMMI',  # Immigration
    'NATU',  # Naturalisation
    'EVEN',  # Generic event
    'FACT',  # Generic fact
)

# Human-readable labels for enumerated date-type codes.
DTYPE_LABELS = {
    0: "regular",
    1: "before",
    2: "after",
    3: "about",
    4: "range",
    5: "span"
}


@dataclass
class ParseResult:
    """The parsed result of a GEDCOM file.

    A `ParseResult` bundles the parsed `FamilyTree` together with
    summary statistics, non-fatal warnings, and cross-reference lookup
    dictionaries that map original GEDCOM xref identifiers to the
    corresponding model objects.

    Attributes:
        tree: The fully populated `FamilyTree` instance.
        stats: Counts of each entity type parsed, keyed by category name.
        warnings: Human-readable messages for non-fatal issues encountered during parsing.
        person_xrefs: Mapping of GEDCOM xref keys (e.g. ``"I1"``) to `Person` instances.
        family_xrefs: Mapping of GEDCOM xref keys (e.g. ``"F1"``) to `Family` instances.
        source_xrefs: Mapping of GEDCOM xref keys (e.g. ``"S1"``) to `Source` instances.
    """

    tree: FamilyTree
    stats: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    person_xrefs: dict[str, Person] = field(default_factory=dict)
    family_xrefs: dict[str, Family] = field(default_factory=dict)
    source_xrefs: dict[str, Source] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Whether the parsing completed without any warnings."""

        return len(self.warnings) == 0

    def summary(self) -> str:
        """Return a human-readable summary of the parsing.

        Returns:
            A string listing entity counts and the number of warnings, if any.
        """

        s = self.stats
        parts = [
            f"{s.get('persons', 0)} persons",
            f"{s.get('families', 0)} families",
            f"{s.get('sources', 0)} sources",
            f"{s.get('places', 0)} places",
            f"{s.get('events', 0)} events",
            f"{s.get('names', 0)} names",
            f"{s.get('citations', 0)} citations",
        ]

        text = f"Parsed {', '.join(parts)}."

        if self.warnings:
            text += f"\n{len(self.warnings)} warning(s)."

        return text


class GedcomParser:
    """Parses GEDCOM 5.5.1 text and produces a populated `FamilyTree`."""

    def __init__(self, tree_name: str = "Imported Tree"):
        """Initialize a GEDCOM parser.

        Args:
            tree_name: Display name stored on the resulting `FamilyTree`.
        """

        self.tree_name = tree_name

        self._id_counters: dict[str, count] = defaultdict(lambda: count(1))

        self.persons: dict[str, Person] = {}
        self.families: dict[str, Family] = {}
        self.sources: dict[str, Source] = {}
        self.places_cache: dict[str, Place] = {}

        self.all_people: list[Person] = []
        self.all_families: list[Family] = []
        self.all_sources: list[Source] = []

        self.family_by_xref: dict[str, Family] = {}

        self.warnings: list[str] = []
        self.stats: dict[str, int] = {
            "persons": 0, "families": 0, "sources": 0,
            "places": 0, "events": 0, "names": 0,
            "citations": 0,
        }

    def _next_id(self, kind: str) -> int:
        """Return the next auto-incrementing integer ID for `kind`.

        Each entity category (`"person"`, `"event"`, `"name"`, etc.)
        has its own independent counter starting at 1.

        Args:
            kind: Entity category key (e.g. `"person"`, `"event"`).

        Returns:
            A positive integer unique within `kind` for this parser instance.
        """

        return next(self._id_counters[kind])

    # ------------------------------------------------------------------
    #  Phase 1 helpers - stateless text-to-tree conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_lines(source: IO[str]) -> list[dict]:
        """Tokenize raw GEDCOM lines from a text stream.

        Each line matching the standard GEDCOM syntax
        `LEVEL [XREF] TAG [VALUE]` is converted to a dict.  Lines that
        are blank or do not match the expected pattern are silently skipped.

        The returned dictionaries contain the following keys:
            - `level` (`int`) - hierarchy depth, 0 for top-level records.
            - `xref` (`str | None`) - cross-reference identifier without `@` delimiters, or `None` if the line has no xref.
            - `tag` (`str`) - the GEDCOM tag (e.g. `"INDI"`, `"NAME"`).
            - `value` (`str`) - the line's value payload (may be empty).
            - `lineno` (`int`) - 1-based source line number for diagnostics.
            - `children` (`list`) - initially empty; populated later by `build_tree`.

        Args:
            source: A readable text IO object yielding GEDCOM lines.

        Returns:
            The parsed GEDCOM lines as a flat list of node dicts.
        """

        lines = []
        skipped = 0
        for lineno, raw in enumerate(source, 1):
            raw = raw.rstrip('\r\n')
            if not raw.strip():
                continue

            m = LINE_RE.match(raw)
            if not m:
                skipped += 1
                logger.debug("Line %d: could not parse %r, skipping", lineno, raw[:80])
                continue

            lines.append({
                'level': int(m.group(1)),
                'xref': m.group(2).strip().strip('@') if m.group(2) else None,
                'tag': m.group(3),
                'value': m.group(4),
                'lineno': lineno,
                'children': [],
            })

        if skipped:
            logger.info("Skipped %d unparseable line(s) during tokenization", skipped)

        return lines

    @staticmethod
    def _build_tree(lines: list[dict]) -> list[dict]:
        """Nest a flat list of GEDCOM node dicts into a tree by level number.

        GEDCOM encodes hierarchy through numeric levels rather than physical
        nesting. This method reconstructs that hierarchy by populating each
        node's children list with its subordinate nodes - i.e. those
        immediately following it whose level is exactly one greater.

        Args:
            lines: Flat list of node dicts.

        Returns:
            A list containing only the level-0 (top-level record) nodes,
            each with its full subtree of descendants in children.
        """

        root: dict = {'children': []}
        stack = [(-1, root)]
        for ln in lines:
            while stack and stack[-1][0] >= ln['level']:
                stack.pop()

            stack[-1][1]['children'].append(ln)
            stack.append((ln['level'], ln))

        return root['children']

    # ------------------------------------------------------------------
    #  Data navigation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def find_children(node: dict, tag: str) -> list[dict]:
        """Return all direct children of `node` whose tag matches `tag`.

        Args:
            node: A parsed GEDCOM node dict with a `children` list.
            tag: The GEDCOM tag to filter by (e.g. `"SOUR"`, `"NAME"`).

        Returns:
            A list of matching child node dicts (may be empty).
        """

        return [c for c in node.get('children', []) if c['tag'] == tag]

    @staticmethod
    def first_child(node: dict, tag: str) -> dict | None:
        """Return the first direct child matching `tag`, or `None`.

        Args:
            node: A parsed GEDCOM node dict with a `children` list.
            tag: The GEDCOM tag to search for.

        Returns:
            The first matching child node dict, or `None`.
        """

        for c in node.get('children', []):
            if c['tag'] == tag:
                return c

        return None

    @staticmethod
    def child_value(node: dict, tag: str, default: str = '') -> str:
        """Return the value string of the first child matching `tag`.

        This is a convenience shortcut for the common pattern of reading a
        single scalar sub-tag (e.g. the `DATE` value under a `BIRT`
        node).

        Args:
            node: A parsed GEDCOM node dict.
            tag: The GEDCOM tag to search for.
            default: Value to return if the tag is not found.

        Returns:
            The value string of the matching child, or `default`.
        """

        for c in node.get('children', []):
            if c['tag'] == tag:
                return c['value']

        return default

    @staticmethod
    def concat_value(node: dict) -> str:
        """Reconstruct the full text value of a node including continuation lines.

        GEDCOM splits long text values across multiple lines using two
        continuation tags:

        - `CONC` - concatenate without a line break (the text was split
          purely for line-length reasons).
        - `CONT` - concatenate with a line break (the break is
          semantically meaningful).

        This method reassembles the original text by walking the node's
        children for these tags in order.

        Args:
            node: A parsed GEDCOM node dict.

        Returns:
            The complete text value with continuations joined.
        """

        parts = [node.get('value', '')]
        for c in node.get('children', []):
            if c['tag'] == 'CONC':
                parts.append(c.get('value', ''))

            elif c['tag'] == 'CONT':
                parts.append('\n' + c.get('value', ''))

        return ''.join(parts)

    # ------------------------------------------------------------------
    #  Date parsing
    # ------------------------------------------------------------------

    @classmethod
    def parse_date_string(cls, raw: str) -> tuple[date | None, date | None, int]:
        """Parse a GEDCOM date string into Python date objects and a type code.

        GEDCOM dates can be exact, qualified with a prefix, or expressed as
        a range or span between two dates.  This method handles all standard forms:

        - Exact: `6 AUG 1993`
        - Qualified: `ABT 1940`, `BEF 1904`, `AFT 1960`, `EST 1930`, `CAL 1950`
        - Range: `BET 1940 AND 1945`
        - Span: `FROM 1946 TO 1949`

        Partial dates (year only, or month + year) are normalized to the
        first day of the unspecified period.

        Returns a tuple of date information`(start_date, end_date, date_type_code)` where:
            - `start_date` is a Python `datetime.date` or `None`.
            - `end_date` is set only for ranges; `None` otherwise.
            - `date_type_code` is an integer (See `DATE_TYPE_MAP`)

        Args:
            raw: The raw GEDCOM date string (the value of a `DATE` tag).

        Returns:
            A tuple of parsed date information.
        """

        if not raw:
            return None, None, 0

        raw = raw.strip()

        match = re.match(r'FROM\s+(.+?)\s+TO\s+(.+)', raw, re.I)
        if match:
            return cls._parse_single_date(match.group(1)), cls._parse_single_date(match.group(2)), 5

        match = re.match(r'BET\s+(.+?)\s+AND\s+(.+)', raw, re.I)
        if match:
            return cls._parse_single_date(match.group(1)), cls._parse_single_date(match.group(2)), 4

        for prefix, dtype in DATE_TYPE_MAP.items():
            if raw.upper().startswith(prefix + ' '):
                return cls._parse_single_date(raw[len(prefix):].strip()), None, dtype

        return cls._parse_single_date(raw), None, 0

    @staticmethod
    def _parse_single_date(raw: str) -> date | None:
        """Parse a single unqualified GEDCOM date into a Python date.

        Attempts to match three formats in order of decreasing specificity:

        1. Full date: `6 AUG 1993` â†' `date(1993, 8, 6)`
        2. Month + year: `AUG 1993` â†' `date(1993, 8, 1)`
        3. Year only: `1993` â†' `date(1993, 1, 1)`

        Args:
            raw: A date string without qualifiers or range markers.

        Returns:
            A Python `~datetime.date`, or `None` if the string could not
            be parsed as any recognized format.
        """

        raw = raw.strip()

        m = re.match(r'(\d{1,2})\s+([A-Z]{3})\s+(\d{4})', raw, re.I)
        if m:
            day, mon, yr = int(m.group(1)), MONTHS.get(m.group(2).upper()), int(m.group(3))
            if mon:
                try:
                    return date(yr, mon, day)

                except ValueError:
                    logger.debug("Invalid date components: day=%d, month=%d, year=%d from %r", day, mon, yr, raw)

        m = re.match(r'([A-Z]{3})\s+(\d{4})', raw, re.I)
        if m:
            mon, yr = MONTHS.get(m.group(1).upper()), int(m.group(2))
            if mon:
                return date(yr, mon, 1)

        m = re.match(r'^(\d{4})$', raw)
        if m:
            return date(int(m.group(1)), 1, 1)

        logger.debug("Could not parse date string: %r", raw)
        return None

    # ------------------------------------------------------------------
    #  Logging and warnings
    # ------------------------------------------------------------------

    def _warn(self, msg: str) -> None:
        """Record a warning and log it at WARNING level.

        Warnings represent non-fatal issues such as an `INDI` record
        referenced by a `FAM` that was not found in the file.  The warning
        is always appended to the `warnings` list regardless of whether a
        callback is set.

        Args:
            msg: The warning text.
        """

        self.warnings.append(msg)
        logger.warning(msg)

    # ------------------------------------------------------------------
    #  Model-building helpers
    # ------------------------------------------------------------------

    def get_or_create_place(self, plac_value: str) -> Place | None:
        """Return a `Place` for the given `PLAC` string, reusing cached instances.

        GEDCOM `PLAC` values are free-text strings, often in a comma-separated
        hierarchical format like `"Salt Lake City, Utah, USA"`.  To avoid
        creating duplicate `Place` objects for the same string, resolved places
        are cached by their raw value.

        Args:
            plac_value: The raw GEDCOM `PLAC` value.

        Returns:
            A `Place` instance, or `None` if `plac_value` is empty.
        """

        if not plac_value:
            return None

        if plac_value in self.places_cache:
            return self.places_cache[plac_value]

        place = Place(self._next_id("place"), plac_value[:255])
        self.places_cache[plac_value] = place
        self.stats["places"] += 1
        logger.debug("Created place: %s", plac_value[:60])
        return place

    def create_event(self, node: dict, event_type: str) -> Event:
        """Build an `Event` from a GEDCOM event or attribute node.

        Looks for `DATE`, `TYPE`, and `PLAC` sub-tags on `node` and
        delegates date parsing to `parse_date_string` and place resolution
        to `get_or_create_place`.

        Args:
            node: A GEDCOM node dict representing an event record (e.g. `BIRT`, `DEAT`, etc.).
            event_type: Display label for the event (e.g. `"Birth"`, `"DEATH"`, etc.).

        Returns:
            A populated `Event` instance.
        """

        date_str = self.child_value(node, "DATE")
        d, d_end, dtype = self.parse_date_string(date_str)
        desc = self.child_value(node, "TYPE") or None

        plac_val = self.child_value(node, "PLAC")
        place = self.get_or_create_place(plac_val) if plac_val else None

        evt = Event(
            id=self._next_id("event"),
            event_type=event_type[:255],
            date=d,
            date_end=d_end,
            date_type=DTYPE_LABELS.get(dtype, "regular"),
            description=desc,
            place=place,
        )

        self.stats["events"] += 1
        return evt

    def create_citation(self, sour_node: dict) -> Citation | None:
        """Build a `Citation` from a GEDCOM `SOUR` pointer node.

        In GEDCOM, a source citation on an individual is expressed as a
        `SOUR` tag whose value is a pointer (xref) to a top-level
        `SOUR` record.  This method resolves that pointer against the
        sources parsed in pass 1.

        If the referenced source was not found (e.g. the file is
        incomplete), a warning is emitted and `None` is returned.

        Args:
            sour_node: A GEDCOM node dict whose value is a source xref (e.g. `@S1@`).

        Returns:
            A `Citation` instance, or `None` if the source could not be resolved.
        """

        xref = sour_node.get("value", "").strip().strip("@")
        source = self.sources.get(xref)
        if not source:
            self._warn(f"Citation references unknown source @{xref}@")
            return None

        page = self.child_value(sour_node, "PAGE") or None

        cite = Citation(
            id=self._next_id("citation"),
            source=source,
            page_or_reference=page[:100] if page else None,
            confidence=1,
        )

        self.stats["citations"] += 1
        return cite

    # ------------------------------------------------------------------
    #  Phase 2 passes - node tree to models
    # ------------------------------------------------------------------

    def _parse_sources(self, nodes: list[dict]) -> None:
        """Create `Source` instances from top-level `SOUR` records.

        Must run before `_parse_individuals` so that `SOUR` citations on `INDI`
        records can be resolved.

        Args:
            nodes: The full list of top-level GEDCOM nodes.
        """

        logger.info("Parsing sources...")
        for node in nodes:
            if node["tag"] != "SOUR" or not node.get("xref"):
                continue

            xref = node["xref"]

            title_node = self.first_child(node, "TITL")
            title = self.concat_value(title_node) if title_node else "Untitled"
            author = self.child_value(node, "AUTH") or None
            pub_node = self.first_child(node, "PUBL")
            pubinfo = self.concat_value(pub_node) if pub_node else None

            src = Source(
                id=self._next_id("source"),
                title=title[:255],
                author=author[:255] if author else None,
                pubinfo=pubinfo[:500] if pubinfo else None,
            )

            self.sources[xref] = src
            self.all_sources.append(src)
            self.stats["sources"] += 1
            logger.debug("SOUR @%s@ -> %s", xref, title[:60])

        logger.info("Parsed %d source(s)", self.stats["sources"])

    def _parse_names(self, node: dict) -> tuple[Name | None, Name | None, Name | None]:
        """Extract `Name` instances from the `NAME` sub-records of an `INDI` node.

        GEDCOM allows multiple `NAME` sub-records on an individual, each
        optionally typed via a `TYPE` sub-tag.  This method categorizes
        them as follows:

            - Primary name: the first `NAME` whose type is `"birth"`
                  (or the first `NAME` overall if no type is specified).
            - Alternate name: the first `NAME` typed `"aka"`.
            - Nickname: derived from a `NICK` sub-tag on any `NAME`.

        Name components are read from the structured sub-tags `GIVN`
        (given name), `SURN` (surname), `NPFX` (name prefix, e.g.
        "Dr."), `NSFX` (name suffix, e.g. "Jr."), and `SPFX` (surname
        prefix, e.g. "van").  If a surname prefix is present it is
        prepended to the surname.

        Args:
            node: A GEDCOM `INDI` node dict.

        Returns:
            A tuple of `(primary_name, alt_name, nick_name)`, any of which may be `None`.
        """

        name_nodes = self.find_children(node, "NAME")
        primary_name = alt_name = nick_name = None

        for i, nn in enumerate(name_nodes):
            ntype = self.child_value(nn, "TYPE", "birth").lower()

            givn = self.child_value(nn, "GIVN") or None
            surn = self.child_value(nn, "SURN") or None
            npfx = self.child_value(nn, "NPFX") or None
            nsfx = self.child_value(nn, "NSFX") or None
            nick = self.child_value(nn, "NICK") or None

            spfx = self.child_value(nn, "SPFX")
            if spfx and surn:
                surn = f"{spfx} {surn}"

            name_obj = Name(
                id=self._next_id("name"),
                given_name=givn[:255] if givn else None,
                surname=surn[:255] if surn else None,
                prefix=npfx[:255] if npfx else None,
                suffix=nsfx[:255] if nsfx else None,
            )

            self.stats["names"] += 1

            if ntype == "birth" and primary_name is None:
                primary_name = name_obj

            elif ntype == "aka" and alt_name is None:
                alt_name = name_obj

            elif i == 0 and primary_name is None:
                primary_name = name_obj

            if nick and nick_name is None:
                nick_name = Name(
                    id=self._next_id("name"),
                    given_name=nick[:255],
                )

                self.stats["names"] += 1

        return primary_name, alt_name, nick_name

    def _parse_individuals(self, nodes: list[dict]) -> None:
        """Create `Person` instances from top-level `INDI` records.

        For each `INDI` record this method extracts:
            - Names (via `_parse_names`).
            - Sex (from the `SEX` sub-tag).
            - Birth and death events (from `BIRT` and `DEAT` sub-records).
            - Additional life events (from tags listed in
              `INDIVIDUAL_EVENT_TAGS`).
            - Source citations (from `SOUR` pointer sub-tags).

        Each resulting `Person` is registered in the `persons` xref index
        so that parsed families can resolve `HUSB`, `WIFE`, and `CHIL` pointers.

        Args:
            nodes: The full list of top-level GEDCOM nodes.
        """

        logger.info("Parsing individuals...")
        for node in nodes:
            if node["tag"] != "INDI" or not node.get("xref"):
                continue

            xref = node["xref"]
            primary_name, alt_name, nick_name = self._parse_names(node)

            sex_raw = self.child_value(node, "SEX", "").strip().upper()
            sex = SEX_MAP.get(sex_raw)

            birth_evt = death_evt = None

            birt_node = self.first_child(node, "BIRT")
            if birt_node:
                birth_evt = self.create_event(birt_node, "Birth")

            deat_node = self.first_child(node, "DEAT")
            if deat_node:
                death_evt = self.create_event(deat_node, "Death")

            events = []
            for tag in INDIVIDUAL_EVENT_TAGS:
                for evt_node in self.find_children(node, tag):
                    evt_type = self.child_value(evt_node, "TYPE") or tag.capitalize()
                    try:
                        events.append(self.create_event(evt_node, evt_type))

                    except Exception as e:
                        self._warn(f"{tag} event for @{xref}@: {e}")

            citations = []
            for sc in self.find_children(node, "SOUR"):
                cite = self.create_citation(sc)
                if cite:
                    citations.append(cite)

            person = Person(
                id=self._next_id("person"),
                sex=sex,
                primary_name=primary_name,
                birth=birth_evt,
                death=death_evt,
                events=events,
                citations=citations,
            )

            self.persons[xref] = person
            self.all_people.append(person)
            self.stats["persons"] += 1
            logger.debug("INDI @%s@ -> %s", xref, primary_name.full_name() if primary_name else "Unknown")

        logger.info("Parsed %d individual(s)", self.stats["persons"])

    def _parse_families(self, nodes: list[dict]) -> None:
        """Create `Family` instances from top-level `FAM` records.

        Each `FAM` record links individuals into a family unit using
        pointer tags:
            - `HUSB` Ã¢â‚¬" xref to the first parent (historically "husband",
              but may be any individual regardless of sex).
            - `WIFE` Ã¢â‚¬" xref to the second parent (historically "wife").
            - `CHIL` Ã¢â‚¬" xref to a child; may appear multiple times.

        These xrefs are resolved against the person index built when parsing
        families.  Unresolved references emit warnings but do not halt parsing.
        An optional `MARR` sub-record produces a marriage `Event`.

        Args:
            nodes: The full list of top-level GEDCOM nodes.
        """

        logger.info("Parsing families...")
        for node in nodes:
            if node["tag"] != "FAM" or not node.get("xref"):
                continue

            xref = node["xref"]

            husb_ref = self.child_value(node, "HUSB").strip().strip("@") or None
            wife_ref = self.child_value(node, "WIFE").strip().strip("@") or None

            parent1 = self.persons.get(husb_ref) if husb_ref else None
            parent2 = self.persons.get(wife_ref) if wife_ref else None

            if husb_ref and not parent1:
                self._warn(f"FAM @{xref}@ HUSB @{husb_ref}@ not found")

            if wife_ref and not parent2:
                self._warn(f"FAM @{xref}@ WIFE @{wife_ref}@ not found")

            child_refs = [c["value"].strip().strip("@") for c in self.find_children(node, "CHIL")]
            children = []
            for cref in child_refs:
                child = self.persons.get(cref)
                if child:
                    children.append(child)

                else:
                    self._warn(f"FAM @{xref}@ CHIL @{cref}@ not found")

            marriage = None
            marr_node = self.first_child(node, "MARR")
            if marr_node:
                try:
                    marriage = self.create_event(marr_node, "Marriage")

                except Exception as e:
                    self._warn(f"Marriage event for FAM @{xref}@: {e}")

            fam = Family(
                id=self._next_id("family"),
                parent1=parent1,
                parent2=parent2,
                children=children,
                marriage=marriage,
            )

            self.family_by_xref[xref] = fam
            self.all_families.append(fam)
            self.stats["families"] += 1
            logger.debug(
                "FAM @%s@ -> %s & %s (%d children)",
                xref, parent1.full_name if parent1 else "?",
                parent2.full_name if parent2 else "?",
                len(children),
            )

        logger.info("Parsed %d family(ies)", self.stats["families"])

    def _log_skipped(self, nodes: list[dict]) -> None:
        """Log counts of recognized but unprocessed top-level record types.

        Currently reports `NOTE` and `OBJE` (multimedia object) records
        so that users are aware of data present in the file that was not
        converted into model instances.

        Args:
            nodes: The full list of top-level GEDCOM nodes.
        """

        note_count = sum(1 for n in nodes if n["tag"] == "NOTE" and n.get("xref"))
        obje_count = sum(1 for n in nodes if n["tag"] == "OBJE" and n.get("xref"))
        if note_count:
            logger.info("Skipped %d NOTE record(s)", note_count)

        if obje_count:
            logger.info("Skipped %d OBJE record(s) (media files)", obje_count)

    def _run(self, nodes: list[dict]) -> FamilyTree:
        """Execute all three parsing passes and assemble the `FamilyTree`.

        Args:
            nodes: Top-level GEDCOM nodes from `build_tree`.

        Returns:
            A `FamilyTree` populated with all parsed entities.
        """

        self._parse_sources(nodes)
        self._parse_individuals(nodes)
        self._parse_families(nodes)
        self._log_skipped(nodes)

        return FamilyTree(
            id=1,
            tree_name=self.tree_name,
            people=self.all_people,
            families=self.all_families,
            sources=self.all_sources,
        )

    # ------------------------------------------------------------------
    #  Public entry points
    # ------------------------------------------------------------------

    @classmethod
    def from_file(
        cls,
        path: str,
        tree_name: str = "Imported Tree",
        **kwargs,
    ) -> ParseResult:
        """Parse a GEDCOM file on disk.

        Args:
            path: Filesystem path to the `.ged` file.
            tree_name: Display name for the resulting tree.
            **kwargs: Forwarded to `__init__` (`on_log`, `on_warn`).

        Returns:
            A `ParseResult` with the tree, stats, warnings, and xref lookups.
        """

        logger.info("Opening GEDCOM file: %s", path)
        with open(path, 'r', encoding='utf-8-sig') as f:
            return cls.from_stream(f, tree_name=tree_name, **kwargs)

    @classmethod
    def from_stream(
        cls,
        stream: IO[str],
        tree_name: str = "Imported Tree",
        **kwargs,
    ) -> ParseResult:
        """Parse GEDCOM data from any readable text stream.

        This is the core entry point through which `from_file` and
        `from_string` both delegate.

        Args:
            stream: A readable text IO object yielding GEDCOM lines
                (e.g. an open file, `sys.stdin`, or a `StringIO`).
            tree_name: Display name for the resulting tree.
            **kwargs: Forwarded to `__init__` (`on_log`, `on_warn`).

        Returns:
            A `ParseResult` with the tree, stats, warnings, and xref lookups.
        """

        parser = cls(tree_name, **kwargs)
        lines = cls._parse_lines(stream)
        nodes = cls._build_tree(lines)
        logger.info("Built tree: %d top-level record(s) from %d line(s)", len(nodes), len(lines))

        tree = parser._run(nodes)

        if parser.warnings:
            logger.warning("Parsing completed with %d warning(s)", len(parser.warnings))

        else:
            logger.info("Parsing completed successfully")

        return ParseResult(
            tree=tree,
            stats=dict(parser.stats),
            warnings=list(parser.warnings),
            person_xrefs=dict(parser.persons),
            family_xrefs=dict(parser.family_by_xref),
            source_xrefs=dict(parser.sources),
        )

    @classmethod
    def from_string(
        cls,
        text: str,
        tree_name: str = "Imported Tree",
        **kwargs,
    ) -> ParseResult:
        """Parse GEDCOM data from an in-memory string.

        Useful for testing or when the content has already been loaded
        into memory.

        Args:
            text: Raw GEDCOM content as a string.
            tree_name: Display name for the resulting tree.
            **kwargs: Forwarded to `__init__` (`on_log`, `on_warn`).

        Returns:
            A `ParseResult` with the tree, stats, warnings, and xref lookups.
        """

        return cls.from_stream(io.StringIO(text), tree_name=tree_name, **kwargs)
