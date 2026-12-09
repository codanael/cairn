"""Read an uploaded CSV file into the JSON rows the import functions of the database take (migration 0008).

Python only reads the file: the encoding, the separator, the header and the shape of each row. Every rule about the
data (classes, names, attributes, relationship rules) is checked in SQL, set-based.
"""

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20_000

CI_FIXED = ("class", "name", "lifecycle", "organization", "criticality", "product_model", "os")
CI_REQUIRED = ("class", "name")
REL_COLUMNS = ("source_class", "source_name", "rel_type", "target_class", "target_name")

IDENTIFIER_PREFIX = "identifier:"  # `identifier:serial_number`: an identifier of the item (ADR 0024)

_CODE = re.compile(r"^[a-z][a-z0-9_]*$")


class CsvError(ValueError):
    """The file cannot be read as a whole: the message says why, in words."""


@dataclass(frozen=True)
class Table:
    header: list[str]
    rows: list[tuple[int, list[str]]]  # (line number in the file, cells)
    separator: str

    @property
    def decimal_comma(self) -> bool:
        """In a file separated by `;` or tab, `12,5` is a decimal number; with `,` it is not."""
        return self.separator != ","


def decode(raw: bytes) -> str:
    """The text of the file: UTF-8, with or without a byte order mark."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvError('the file is not UTF-8 text: save it as "CSV UTF-8" and try again') from exc
    if "\x00" in text:
        raise CsvError("the file has a NUL character: it is not a text file")
    return text


def _separator(first_line: str) -> str:
    """Comma, semicolon or tab: the one the header line uses most. Spreadsheets in many languages write `;`."""
    counts = {sep: first_line.count(sep) for sep in (",", ";", "\t")}
    best = max(counts, key=lambda sep: counts[sep])
    return best if counts[best] > 0 else ","


def read(text: str) -> Table:
    """Header (lower case, trimmed) and the non-blank rows, each with its line number."""
    lines = text.splitlines()
    first = next((line for line in lines if line.strip()), None)
    if first is None:
        raise CsvError("the file is empty")
    separator = _separator(first)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True)
    header: list[str] | None = None
    rows: list[tuple[int, list[str]]] = []
    start = 1
    try:
        for cells in reader:
            line = start
            start = reader.line_num + 1
            if not any(c.strip() for c in cells):
                continue
            if header is None:
                header = [c.strip().lower() for c in cells]
                continue
            rows.append((line, cells))
            if len(rows) > MAX_ROWS:
                raise CsvError(f"the file has more than {MAX_ROWS} rows: split it")
    except csv.Error as exc:
        raise CsvError(f"line {start}: the file is not valid CSV ({exc}); check the quotes") from exc
    if header is None:
        raise CsvError("the file is empty")
    header, rows = _drop_empty_trailing_columns(header, rows)
    unnamed = [str(n + 1) for n, h in enumerate(header) if not h]
    if unnamed:
        raise CsvError(f"these columns have no name in the header: column {', '.join(unnamed)}")
    duplicates = sorted({h for h in header if header.count(h) > 1})
    if duplicates:
        raise CsvError(f"the header has these columns more than once: {', '.join(duplicates)}")
    if not rows:
        raise CsvError("the file has a header but no rows")
    return Table(header, rows, separator)


def _drop_empty_trailing_columns(
    header: list[str], rows: list[tuple[int, list[str]]]
) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Spreadsheets often save empty columns after the last one (`class,name,,`): drop them when they hold nothing."""
    keep = len(header)
    while keep > 0 and not header[keep - 1] and all(not "".join(c[keep - 1 : keep]).strip() for _, c in rows):
        keep -= 1
    if keep == len(header):
        return header, rows
    return header[:keep], [(line, cells[:keep] + [c for c in cells[keep:] if c.strip()]) for line, cells in rows]


def _shape_error(header: Sequence[str], cells: Sequence[str]) -> str | None:
    if len(cells) > len(header):
        extra = [c for c in cells[len(header) :] if c.strip()]
        if extra:
            return f"the row has {len(cells)} cells but the header has {len(header)} columns"
    return None


def ci_rows(table: Table) -> list[dict[str, object]]:
    """Rows for cmdb.import_cis(): columns `class`, `name`, optional `lifecycle`, `organization` (a name or a path
    from the root, separated by `/`), `criticality`, `product_model` and `os` (`manufacturer/model` or
    `manufacturer/model/version`), `identifier:<kind>` for identifiers (ADR 0024), then attribute codes."""
    header = table.header
    missing = [c for c in CI_REQUIRED if c not in header]
    if missing:
        raise CsvError(f"the header needs the columns: {', '.join(missing)}")
    idents = {h: h.removeprefix(IDENTIFIER_PREFIX) for h in header if h.startswith(IDENTIFIER_PREFIX)}
    bad = [h for h in header if h not in CI_FIXED and not _CODE.match(idents.get(h, h))]
    if bad:
        raise CsvError(f"these columns are not attribute codes: {', '.join(bad)}")
    out: list[dict[str, object]] = []
    for line, cells in table.rows:
        value = dict(zip(header, cells, strict=False))
        row: dict[str, object] = {
            "line": line,
            "class": value.get("class", "").strip().lower(),
            "name": value.get("name", ""),
            "lifecycle": value.get("lifecycle", "").strip().lower(),
            "organization": value.get("organization", "").strip(),
            "criticality": value.get("criticality", "").strip(),
            "product_model": value.get("product_model", "").strip(),
            "os": value.get("os", "").strip(),
            "attrs": {h: v for h, v in value.items() if h not in CI_FIXED and h not in idents and v.strip()},
            "identifiers": {idents[h]: v.strip() for h, v in value.items() if h in idents and v.strip()},
        }
        error = _shape_error(header, cells)
        if error:
            row["error"] = error
        out.append(row)
    return out


def relationship_rows(table: Table) -> list[dict[str, object]]:
    """Rows for cmdb.import_relationships(): the columns of REL_COLUMNS, in any order, then attribute codes of the
    relationship types (ADR 0024). Empty cells are left out."""
    missing = [c for c in REL_COLUMNS if c not in table.header]
    if missing:
        raise CsvError(f"the header needs the columns: {', '.join(missing)}")
    bad = [h for h in table.header if h not in REL_COLUMNS and not _CODE.match(h)]
    if bad:
        raise CsvError(f"these columns are not attribute codes: {', '.join(bad)}")
    out: list[dict[str, object]] = []
    for line, cells in table.rows:
        value = dict(zip(table.header, cells, strict=False))
        row: dict[str, object] = {"line": line, **{c: value.get(c, "") for c in REL_COLUMNS}}
        row["attrs"] = {h: v for h, v in value.items() if h not in REL_COLUMNS and v.strip()}
        for code in ("source_class", "rel_type", "target_class"):
            row[code] = str(row[code]).strip().lower()
        error = _shape_error(table.header, cells)
        if error:
            row["error"] = error
        out.append(row)
    return out
