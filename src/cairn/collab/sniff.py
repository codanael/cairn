"""The type of a file, from its first bytes (phase 7 step 2, ADR 0068). The `Content-Type` the client sends is ignored.

A small table of our own: PDF, PNG, JPEG, GIF, ZIP (so also docx, xlsx and pptx) and text that is valid UTF-8 with no
NUL. Everything else is `application/octet-stream`. A program is refused: Windows (`MZ`), ELF, Mach-O and scripts
(`#!`); `collab.is_executable` of migration 0080 holds the same list, and the database checks it again.

The text check reads the file in slices, so it never makes a second copy of the whole file.
"""

import codecs

__all__ = ["MEDIA_TYPES", "is_executable", "media_type"]

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"PK\x03\x04", "application/zip"),
    (b"PK\x05\x06", "application/zip"),  # an empty archive
)
TEXT = "text/plain"
OTHER = "application/octet-stream"
MEDIA_TYPES = frozenset({t for _, t in _SIGNATURES} | {TEXT, OTHER})
"""Every type a file can have; the same list as the check of `collab.attachment.media_type`."""

_PROGRAMS = (
    b"MZ",  # Windows and DOS programs
    b"#!",  # scripts
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",  # Mach-O 32 bits
    b"\xfe\xed\xfa\xcf",  # Mach-O 64 bits
    b"\xce\xfa\xed\xfe",  # the same, other byte order
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",  # Mach-O fat binary (and Java classes)
)
_SLICE = 64 * 1024

type Bytes = bytes | bytearray | memoryview


def is_executable(data: Bytes) -> bool:
    """Does the file start like a program or a script?"""
    head = bytes(data[:4])
    return head.startswith(_PROGRAMS)


def _is_text(data: Bytes) -> bool:
    view = memoryview(data)
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        for start in range(0, len(view), _SLICE):
            part = view[start : start + _SLICE].tobytes()  # one slice at a time: never a copy of the whole file
            if b"\x00" in part:
                return False
            decoder.decode(part)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def media_type(data: Bytes) -> str:
    """The type of the file: one of MEDIA_TYPES."""
    head = bytes(data[:8])
    for signature, found in _SIGNATURES:
        if head.startswith(signature):
            return found
    return TEXT if _is_text(data) else OTHER
