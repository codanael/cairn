"""Reading an uploaded SBOM file (ADR 0038): CycloneDX JSON, versions 1.4 to 1.7, with the standard library only.

The file is never trusted. It is at most 10 MiB (the API stops reading the body past that), UTF-8 JSON with no `NaN`,
no infinite or huge number, no text longer than 1 MiB, no text the database cannot store (a NUL character, a lone
surrogate), no structure nested more than 100 levels, and at most 50,000 components nested at most 32 levels. Duplicate
`bom-ref` values and missing fields are not errors: the loader in the database reads what it can. Only the shape is
checked here; the database loads the components (`vuln.upload_sbom`).
"""

import json
import math

__all__ = ["MAX_BYTES", "MAX_COMPONENTS", "SbomError", "read_sbom", "versions_text"]

MAX_BYTES = 10 * 1024 * 1024
MAX_COMPONENTS = 50_000
MAX_NESTING = 32  # levels of nested components
_MAX_DEPTH = 100  # levels of JSON
_MAX_TEXT = 1024 * 1024
_VERSIONS = ("1.4", "1.5", "1.6", "1.7")  # the one place of the versions; the database has vuln.sbom_versions()
_NOT_CYCLONEDX = "the file is not a CycloneDX SBOM in JSON"


def versions_text() -> str:
    """The versions Cairn reads, in words: `1.4, 1.5, 1.6 and 1.7`."""
    return f"{', '.join(_VERSIONS[:-1])} and {_VERSIONS[-1]}"


class SbomError(ValueError):
    """The file cannot be loaded: the message says why, in words."""


def _number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    return value


def _constant(text: str) -> object:
    raise ValueError(f"{text} is not JSON")


def _check_text(text: str) -> None:
    if len(text) > _MAX_TEXT:
        raise SbomError("a text in the file is longer than 1 MiB")
    if "\x00" in text:
        raise SbomError("the file holds a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise SbomError("the file holds a character that is not valid Unicode") from None


def _check_tree(doc: object) -> None:
    """Every text and the depth of the JSON value, without recursion."""
    stack: list[tuple[object, int]] = [(doc, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > _MAX_DEPTH:
            raise SbomError(f"the file is nested more than {_MAX_DEPTH} levels deep")
        if isinstance(node, str):
            _check_text(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                _check_text(str(k))
                stack.append((v, depth + 1))
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)


def _components(node: object) -> list[object]:
    if isinstance(node, dict):
        found = node.get("components")
        if isinstance(found, list):
            return found
    return []


def _count_components(doc: dict[str, object]) -> int:
    metadata = doc.get("metadata")
    main = metadata.get("component") if isinstance(metadata, dict) else None
    stack: list[tuple[object, int]] = [(c, 1) for c in [*_components(doc), *_components(main)]]
    count = 0
    while stack:
        node, depth = stack.pop()
        if not isinstance(node, dict):
            continue
        if depth > MAX_NESTING:
            raise SbomError(f"the components of the SBOM are nested more than {MAX_NESTING} levels deep")
        count += 1
        if count > MAX_COMPONENTS:
            raise SbomError(f"the SBOM has more than {MAX_COMPONENTS:,} components")
        stack.extend((c, depth + 1) for c in _components(node))
    return count


def read_sbom(raw: bytes) -> dict[str, object]:
    """The SBOM of an uploaded file, checked. Raises SbomError with a plain message."""
    if len(raw) > MAX_BYTES:
        raise SbomError("the file is larger than 10 MiB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SbomError("the file is not UTF-8 text") from None
    try:
        doc: object = json.loads(text, parse_float=_number, parse_constant=_constant)
    except RecursionError:
        raise SbomError(f"the file is nested more than {_MAX_DEPTH} levels deep") from None
    except ValueError:
        raise SbomError(_NOT_CYCLONEDX) from None
    _check_tree(doc)
    if not isinstance(doc, dict) or doc.get("bomFormat") != "CycloneDX":
        raise SbomError(_NOT_CYCLONEDX)
    version = doc.get("specVersion")
    if version not in _VERSIONS:
        shown = version[:20] if isinstance(version, str) else "of no version"
        raise SbomError(f"the SBOM is CycloneDX {shown}: Cairn reads the versions {versions_text()}")
    if "components" in doc and not isinstance(doc["components"], list):
        raise SbomError("the components of the SBOM are not a list")
    _count_components(doc)
    return doc
