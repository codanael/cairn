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

CI_FIXED = ("class", "name", "lifecycle")
CI_REQUIRED = ("class", "name")
REL_COLUMNS = ("source_class", "source_name", "rel_type", "target_class", "target_name")

_CODE = re.compile(r"^[a-z][a-z0-9_]*$")


class CsvError(ValueError):
    """The file cannot be read as a whole: the message says why, in words."""


@dataclass(frozen=True)
class Table:
    header: list[str]
    rows: list[tuple[int, list[str]]]  # (line number in the file, cells)


def decode(raw: bytes) -> str:
    """The text of the file: UTF-8, with or without a byte order mark."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvError('the file is not UTF-8 text: save it as "CSV UTF-8" and try again') from exc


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
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_separator(first), strict=False)
    header: list[str] | None = None
    rows: list[tuple[int, list[str]]] = []
    start = 1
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
    if header is None:
        raise CsvError("the file is empty")
    duplicates = sorted({h for h in header if header.count(h) > 1})
    if duplicates:
        raise CsvError(f"the header has these columns more than once: {', '.join(duplicates)}")
    if not rows:
        raise CsvError("the file has a header but no rows")
    return Table(header, rows)


def _shape_error(header: Sequence[str], cells: Sequence[str]) -> str | None:
    if len(cells) > len(header):
        extra = [c for c in cells[len(header) :] if c.strip()]
        if extra:
            return f"the row has {len(cells)} cells but the header has {len(header)} columns"
    return None


def ci_rows(table: Table) -> list[dict[str, object]]:
    """Rows for cmdb.import_cis(): columns `class`, `name`, optional `lifecycle`, then attribute codes."""
    header = table.header
    missing = [c for c in CI_REQUIRED if c not in header]
    if missing:
        raise CsvError(f"the header needs the columns: {', '.join(missing)}")
    bad = [h for h in header if h not in CI_FIXED and not _CODE.match(h)]
    if bad:
        raise CsvError(f"these columns are not attribute codes: {', '.join(bad)}")
    out: list[dict[str, object]] = []
    for line, cells in table.rows:
        value = dict(zip(header, cells, strict=False))
        row: dict[str, object] = {
            "line": line,
            "class": value.get("class", ""),
            "name": value.get("name", ""),
            "lifecycle": value.get("lifecycle", ""),
            "attrs": {h: v for h, v in value.items() if h not in CI_FIXED and v.strip()},
        }
        error = _shape_error(header, cells)
        if error:
            row["error"] = error
        out.append(row)
    return out


def relationship_rows(table: Table) -> list[dict[str, object]]:
    """Rows for cmdb.import_relationships(): the columns of REL_COLUMNS, in any order."""
    missing = [c for c in REL_COLUMNS if c not in table.header]
    if missing:
        raise CsvError(f"the header needs the columns: {', '.join(missing)}")
    extra = [h for h in table.header if h not in REL_COLUMNS]
    if extra:
        raise CsvError(f"unknown columns: {', '.join(extra)}")
    out: list[dict[str, object]] = []
    for line, cells in table.rows:
        value = dict(zip(table.header, cells, strict=False))
        row: dict[str, object] = {"line": line, **{c: value.get(c, "") for c in REL_COLUMNS}}
        error = _shape_error(table.header, cells)
        if error:
            row["error"] = error
        out.append(row)
    return out
