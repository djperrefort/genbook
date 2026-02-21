# Genbook

Genbook turns a GEDCOM genealogy file and a YAML book plan into a
print-ready HTML family history book. It parses the standard GEDCOM 5.5.1
format, resolves all cross-references into a structured in-memory model,
and renders the result through Jinja2 templates styled for book-quality
typesetting with [Prince](https://www.princexml.com/) or any other
HTML-to-PDF pipeline.

## Installation

```
pip install genbook
```

## Quick start

Genbook ships with an example GEDCOM file and book plan in the `example/`
directory. Start by inspecting the GEDCOM file to see the available
data and their unique cross-reference identifiers:

```
genbook inspect example/gallagher.ged
```

```
Individuals
------------------------------------------------------------
  @I1@  Séamus Gallagher  (1815–1882)
  @I2@  Aoife Brennan  (1818–1891)
  @I3@  Patrick Gallagher  (1840–1918)
  ...

Families
------------------------------------------------------------
  @F1@  Séamus Gallagher & Aoife Brennan  m. 1839  (5 children)
  @F2@  Patrick Gallagher & Margaret O'Sullivan  m. 1865  (2 children)
  ...

Sources
------------------------------------------------------------
  @S1@  Parish Records of Schull, County Cork
  @S2@  United States Federal Census, 1870
  ...
```

A book plan is a YAML file that defines the structure of your book —
which chapters to include, what narrative text to use, and which people
and families to feature in each chapter (see `example/bookplan.yaml`
for a complete example). Book plans reference data from the GEDCOM
file using the cross-reference identifiers listed by the `inspect`
command.

To compile a book into HTML format, pass the input GEDCOM data and book
plan to the `build` command. This will parse the GEDCOM data, assemble
the chapters defined in the book plan, and write a complete HTML
document to the output directory.

```
genbook build example/gallagher.ged example/bookplan.yaml -o output/book.html
```

To convert the HTML to a PDF with Prince:

```
prince output/book.html -o output/book.pdf
```

## Book plan format

A book plan is a YAML file with a top-level `sections` list. Each entry
has a `type` key and type-specific fields. People, families, and sources
are referenced by their GEDCOM xref identifiers (e.g. `@I1@`, `@F2@`,
`@S3@`).

### Section types

**cover** — Title page.

```yaml
- type: cover
  subtitle: "From County Cork to the New World"
  date_range: "1815 – Present"
```

**frontmatter** — Dedication, author credit, colophon.

```yaml
- type: frontmatter
  author: "Margaret Gallagher Walsh"
  year: 2025
  dedication: "For Séamus and Aoife..."
  description: "Tracing the descendants of..."
  colophon: "This book was compiled from..."
```

**chapter** — A content chapter with narrative, families, and individuals.

```yaml
- type: chapter
  title: "The Old Country"
  subtitle: "Schull, County Cork · 1815–1847"
  narrative: |
    Séamus Gallagher was born on the 12th of March, 1815...
  families:
    - "@F1@"
  people:
    - "@I1@"
    - "@I2@"
```

**sources** — Bibliography page. When `sources` is omitted, all sources
from the GEDCOM file are included automatically.

```yaml
- type: sources
  introduction: "The following sources were consulted..."
```

A table of contents and an alphabetical index of names are generated
automatically during the build and do not need to be listed in the plan.

## Project structure

```
genbook/
├── book/
│   ├── plan.py           # BookPlan: YAML loading, build, rendering
│   ├── sections.py       # Section type definitions (Cover, Chapter, etc.)
│   ├── templates/        # Jinja2 HTML templates
│   └── static/           # CSS stylesheets
├── gedcom/
│   ├── models.py         # Data model (Person, Family, Event, etc.)
│   └── parse.py          # GEDCOM 5.5.1 parser
├── cli.py                # Command-line interface
└── example/
    ├── gallagher.ged     # Sample GEDCOM file
    └── bookplan.yaml     # Sample book plan
```
