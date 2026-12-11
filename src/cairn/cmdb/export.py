"""Write the rows of a query as a CSV or an Excel file, block by block (roadmap 6.2, ADR 0054).

The database gives the rows (`cmdb.search_rows`, migration 0059): a header with the columns, then one list of texts
per item. This file only turns them into bytes, as they come, so an export of 100,000 rows never sits whole in memory.

- CSV: UTF-8 with a byte order mark, lines end in CRLF, comma or semicolon. With code headers the columns have the
  names of the CSV import, so a file can be edited and imported again. A cell that a spreadsheet would run as a
  formula gets a leading `'` (unless `raw`).
- Excel: our own minimal writer of the OOXML format on `zipfile` (no new dependency, design section 4). One sheet,
  inline strings (a text cell is never a formula), number, date and true/false cells, a bold and frozen header with a
  filter. The sheet is a zip entry written as a stream: its size is not known in advance.
"""

import asyncio
import csv
import io
import re
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from cairn.cmdb.csv_rows import CI_FIXED

CSV_TYPE = "text/csv; charset=utf-8"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET = "Items"
MAX_CELL = 32_767  # Excel keeps at most this many characters in a cell
MAX_SHEET_BYTES = 2**31 - 2**24  # the sheet is a zip entry without ZIP64: stop well before 2 GiB

Rows = AsyncIterator[Sequence[object]]
"""Blocks of rows; a row is a list with one text (or None) per column."""


class ExportColumn(BaseModel):
    field: str
    label: str | None
    kind: str


class ExportHeader(BaseModel):
    """The first row of `cmdb.search_rows`: the columns of the file, in order."""

    columns: list[ExportColumn]


class ExportSlots:
    """Exports that may run at the same time in this process (design section 3.1: 2; a third is answered 429)."""

    def __init__(self, size: int) -> None:
        self.free = size

    def take(self) -> bool:
        if self.free <= 0:
            return False
        self.free -= 1
        return True

    def give(self) -> None:
        self.free += 1


class ReaderGone(Exception):
    """The reader of a file went away before its end: the transaction of the export is rolled back."""


class FileResponse(StreamingResponse):
    """A streamed file that always ends its export: Starlette leaves the body unread, not closed, when the reader goes
    away, so `on_close` ends the transaction and gives the slot back at once instead of when Python collects it.

    The file must be sent within `seconds`: a reader that reads very slowly, or stops reading but keeps the connection
    open, would otherwise hold a slot, a pooled connection and an open transaction for ever. Past the limit the
    download stops (a broken file for the reader) and the export ends as if the reader had gone away."""

    def __init__(
        self,
        content: AsyncIterator[bytes],
        on_close: Callable[[], Awaitable[None]],
        *,
        media_type: str,
        headers: Mapping[str, str],
        seconds: float,
    ) -> None:
        super().__init__(content, media_type=media_type, headers=headers)
        self._content = content
        self._on_close = on_close
        self._seconds = seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with asyncio.timeout(self._seconds):
                await super().__call__(scope, receive, send)
        finally:
            close = getattr(self._content, "aclose", None)
            if close is not None:
                await close()
            await self._on_close()


# --- Names -----------------------------------------------------------------------------------------------------------


def header_names(columns: Sequence[ExportColumn], labels: bool) -> list[str]:
    """The names of the header row. Codes: the columns of the CSV import (`os` for `os_model`, the code of an
    attribute without `attr:`), or the field name when that would clash. Labels: the labels people read."""
    if labels:
        return [c.label or c.field for c in columns]
    fields = {c.field for c in columns}
    out: list[str] = []
    for c in columns:
        name = c.field
        if name == "os_model":
            name = "os"
        elif name.startswith("attr:") and name[5:] not in CI_FIXED and name[5:] not in fields:
            name = name[5:]
        out.append(name)
    if len(set(out)) < len(out):  # a code that equals another column: keep the field names
        return [c.field for c in columns]
    return out


_CLASS_CODE = re.compile(r"[a-z][a-z0-9_]{0,62}")


def file_name(class_code: str | None, extension: Literal["csv", "xlsx"], today: date) -> str:
    """The name of the file: `cairn-<class>-<date>.<extension>`. Only a class code made of plain letters, digits
    and `_` goes into it, so nothing of the request can break the Content-Disposition header."""
    part = class_code if class_code is not None and _CLASS_CODE.fullmatch(class_code) else "items"
    return f"cairn-{part}-{today.isoformat()}.{extension}"


def _cells(row: object, width: int) -> list[str | None]:
    if not isinstance(row, list) or len(row) != width or not all(v is None or isinstance(v, str) for v in row):
        raise TypeError("an export row is a list with one text or null per column")
    return row


# --- CSV -------------------------------------------------------------------------------------------------------------

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_NUMBER_LIKE = re.compile(r"[+-]?[0-9][0-9 .,]*")


def protect(text: str) -> str:
    """A cell a spreadsheet would run as a formula (it starts with `=`, `+`, `-`, `@`, a tab or a carriage return)
    gets a leading `'`. A number written that way (`-5`, `+33 1 23 45 67 89`: only digits, spaces, `.` and `,`) cannot
    call anything and stays as it is, so phone numbers and negative numbers import again unchanged."""
    if text.startswith(_FORMULA_START) and not _NUMBER_LIKE.fullmatch(text):
        return "'" + text
    return text


async def csv_file(
    columns: Sequence[ExportColumn], blocks: Rows, *, semicolon: bool, labels: bool, raw: bool
) -> AsyncIterator[bytes]:
    """The CSV file, one chunk per block of rows. With `semicolon`, numbers use a decimal comma, as Excel in French
    reads them (the CSV import reads both in such a file)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";" if semicolon else ",", lineterminator="\r\n")
    numbers = [c.kind == "number" for c in columns]

    def cell(value: str | None, number: bool) -> str:
        if value is None:
            return ""
        if number and semicolon:
            value = value.replace(".", ",")
        return value if raw else protect(value)

    def take() -> bytes:
        out = buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate()
        return out

    writer.writerow([cell(name, False) for name in header_names(columns, labels)])
    yield b"\xef\xbb\xbf" + take()
    async for block in blocks:
        for row in block:
            writer.writerow([cell(v, n) for v, n in zip(_cells(row, len(columns)), numbers, strict=True)])
        yield take()


# --- Excel -----------------------------------------------------------------------------------------------------------

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

_CONTENT_TYPES = (
    _HEAD + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    "</Types>"
)
_ROOT_RELS = (
    _HEAD + f'<Relationships xmlns="{_PKG}">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="xl/workbook.xml"/></Relationships>'
)
_WORKBOOK_RELS = (
    _HEAD + f'<Relationships xmlns="{_PKG}">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/></Relationships>'
)
# Styles: 0 normal, 1 bold (the header), 2 a date, 3 a date and time.
_STYLES = (
    _HEAD + f'<styleSheet xmlns="{_MAIN}">'
    '<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
    '<numFmt numFmtId="165" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts>'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)
_SHEET_START = (
    _HEAD + f'<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}">'
    '<sheetViews><sheetView workbookViewId="0" tabSelected="1">'
    '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
    '<selection pane="bottomLeft"/></sheetView></sheetViews>'
    '<sheetFormatPr defaultRowHeight="15"/><sheetData>'
)

# Characters XML 1.0 does not allow (control characters but tab and line breaks, lone surrogates, U+FFFE, U+FFFF).
_NOT_XML = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
# Excel reads `_x0041_` in a text as the character U+0041: the underscore that starts such a sequence is written
# `_x005F_`. A lookahead, so the closing `_` of one sequence can start the next (`_x0041_x0042_`).
_EXCEL_ESCAPE = re.compile(r"_(?=x[0-9A-Fa-f]{4}_)")
_NUMBER = re.compile(r"-?[0-9]{1,15}(\.[0-9]+)?")
_EPOCH = date(1899, 12, 30)  # day 0 of Excel's dates (from 1900-03-01 on, past its 1900 leap year mistake)
_FIRST_DAY = date(1900, 3, 1)


def xml_text(text: str) -> str:
    """A text as the content of an XML element that Excel shows as it is: characters XML forbids are removed, the
    text is cut at Excel's limit, `_xHHHH_` is kept literal, `&`, `<` and `>` are escaped and a carriage return
    survives XML's line-end handling."""
    text = _NOT_XML.sub("", text)[:MAX_CELL]
    text = _EXCEL_ESCAPE.sub("_x005F_", text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", "&#13;")


def column_letters(n: int) -> str:
    """The letters of column n (0 is A, 26 is AA)."""
    out = ""
    n += 1
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(65 + rest) + out
    return out


def _serial(value: str, kind: str) -> str | None:
    """A date or a date and time as an Excel day number (a time in UTC), or None when the text is not one or is
    before 1900-03-01."""
    try:
        if kind == "date":
            day = date.fromisoformat(value)
            return str((day - _EPOCH).days) if len(value) == 10 and day >= _FIRST_DAY else None
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    moment = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    if moment.date() < _FIRST_DAY:
        return None
    seconds = moment.hour * 3600 + moment.minute * 60 + moment.second + moment.microsecond / 1e6
    return repr((moment.date() - _EPOCH).days + seconds / 86400)


def _text_cell(ref: str, value: str, style: str = "") -> str:
    return f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{xml_text(value)}</t></is></c>'


def _cell(ref: str, value: str, kind: str) -> str:
    if kind == "number" and _NUMBER.fullmatch(value):
        return f'<c r="{ref}"><v>{value}</v></c>'
    if kind == "bool" and value in ("true", "false"):
        return f'<c r="{ref}" t="b"><v>{1 if value == "true" else 0}</v></c>'
    if kind in ("date", "timestamp"):
        serial = _serial(value, kind)
        if serial is not None:
            return f'<c r="{ref}" s="{2 if kind == "date" else 3}"><v>{serial}</v></c>'
    return _text_cell(ref, value)


class _Sink:
    """The output of the zip writer: bytes wait here until the next chunk is given. It cannot seek, so `zipfile`
    writes each entry with a data descriptor (sizes after the data)."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None

    def take(self) -> bytes:
        out = b"".join(self._parts)
        self._parts.clear()
        return out


def _entry(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


async def xlsx_file(columns: Sequence[ExportColumn], blocks: Rows, *, labels: bool) -> AsyncIterator[bytes]:
    """The Excel file, one chunk per block of rows. The parts: `[Content_Types].xml`, `_rels/.rels`,
    `xl/worksheets/sheet1.xml` (written as it comes), then `xl/workbook.xml` (it names the range of the filter, known
    at the end), `xl/_rels/workbook.xml.rels` and `xl/styles.xml`."""
    sink = _Sink()
    names = header_names(columns, labels)
    kinds = [c.kind for c in columns]
    letters = [column_letters(n) for n in range(len(columns))]
    names = [f"{n} (UTC)" if k == "timestamp" else n for n, k in zip(names, kinds, strict=True)]
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_DEFLATED) as book:
        book.writestr(_entry("[Content_Types].xml"), _CONTENT_TYPES)
        book.writestr(_entry("_rels/.rels"), _ROOT_RELS)
        line = 1
        size = 0
        with book.open(_entry("xl/worksheets/sheet1.xml"), "w") as sheet:
            head = "".join(_text_cell(f"{x}1", n, ' s="1"') for x, n in zip(letters, names, strict=True))
            sheet.write(f'{_SHEET_START}<row r="1">{head}</row>'.encode())
            yield sink.take()
            async for block in blocks:
                parts: list[str] = []
                for row in block:
                    line += 1
                    cells = _cells(row, len(columns))
                    parts.append(f'<row r="{line}">')
                    parts.extend(
                        _cell(f"{x}{line}", v, k)
                        for x, v, k in zip(letters, cells, kinds, strict=True)
                        if v is not None
                    )
                    parts.append("</row>")
                data = "".join(parts).encode()
                size += len(data)
                if size > MAX_SHEET_BYTES:
                    raise ValueError("the sheet is too large for one file: add a condition or fewer columns")
                sheet.write(data)
                yield sink.take()
            span = f"$A$1:${letters[-1]}${line}"
            sheet.write(f'</sheetData><autoFilter ref="{span.replace("$", "")}"/></worksheet>'.encode())
        book.writestr(
            _entry("xl/workbook.xml"),
            _HEAD + f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><bookViews><workbookView/></bookViews>'
            f'<sheets><sheet name="{SHEET}" sheetId="1" r:id="rId1"/></sheets>'
            f'<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
            f"{SHEET}!{span}</definedName></definedNames></workbook>",
        )
        book.writestr(_entry("xl/_rels/workbook.xml.rels"), _WORKBOOK_RELS)
        book.writestr(_entry("xl/styles.xml"), _STYLES)
    yield sink.take()


@dataclass(frozen=True)
class Options:
    """What the caller asked for the file."""

    file_format: Literal["csv", "xlsx"]
    semicolon: bool
    labels: bool
    raw: bool


def write(columns: Sequence[ExportColumn], blocks: Rows, options: Options) -> AsyncIterator[bytes]:
    if options.file_format == "xlsx":
        return xlsx_file(columns, blocks, labels=options.labels)
    return csv_file(columns, blocks, semicolon=options.semicolon, labels=options.labels, raw=options.raw)
