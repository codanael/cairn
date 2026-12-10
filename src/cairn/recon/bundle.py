"""A JSON bundle: items and their links in Cairn's own field names (roadmap 4.4, part 2, ADR 0034).

A bundle is one JSON object::

    {"source": "bundle-demo", "full": false,
     "cis": [{"key": "srv-1", "class": "server", "name": "srv-1", "lifecycle": "active",
              "organization": "Group/Retail", "attrs": {"cpu_count": 4},
              "identifiers": {"serial_number": "X1"},
              "links": [{"rel_type": "runs_on", "to": "esx-1"}]}],
     "relationships": [{"from": "app-1", "rel_type": "runs_on", "to": "srv-1"}]}

Each item becomes a record of the type `ci` of the push source `source`, with the identity mapping (no mapping rows
other than `identity`). A link names another item of the bundle by its `key` (or an item by an identifier:
`{"rel_type", "to_identifier": {"kind", "value"}}`); `relationships` are links written apart, added to the record of
their `from` item. A link to a key that is not in the bundle is a problem: nothing is loaded.

Standard library only: the command line loader (`python -m cairn.recon.load`) uses this module without the API's
dependencies.
"""

from dataclasses import dataclass, field

RECORD_TYPE = "ci"
MAX_KEY = 500
MAX_PROBLEMS = 50
MAX_LINKS = 1000

_ITEM_FIELDS = {"key", "class", "name", "lifecycle", "organization", "attrs", "identifiers", "links"}
_PAYLOAD_FIELDS = ("class", "name", "lifecycle", "organization", "attrs", "identifiers")
_LINK_FIELDS = {"rel_type", "to", "to_identifier", "direction"}
_RELATIONSHIP_FIELDS = {"from", "rel_type", "to", "direction"}


class BundleError(ValueError):
    """The bundle cannot be loaded: every problem found, in the order of the file (at most MAX_PROBLEMS)."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        shown = problems[:MAX_PROBLEMS]
        more = len(problems) - len(shown)
        super().__init__("; ".join(shown) + (f"; and {more} more problems" if more else ""))


@dataclass
class Bundle:
    """A checked bundle: the code of its source, whether it holds every item of the source, and its records as the
    push API takes them (`{"type", "key", "payload", "links"}`)."""

    source: str
    full: bool
    records: list[dict[str, object]] = field(default_factory=list)
    relationships: int = 0


def _text(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _link(where: str, raw: object, fields: set[str], problems: list[str]) -> dict[str, object] | None:
    """A link as the engine takes it, or None (with a problem) when it is not one."""
    if not isinstance(raw, dict):
        problems.append(f"{where}: a link is an object")
        return None
    extra = sorted(set(raw) - fields)
    if extra:
        problems.append(f"{where}: unknown fields {', '.join(extra)}")
        return None
    if not _text(raw.get("rel_type")):
        problems.append(f"{where}: a link needs a rel_type")
        return None
    direction = raw.get("direction", "out")
    if direction not in ("out", "in"):
        problems.append(f'{where}: the direction of a link is "out" or "in"')
        return None
    to, ident = raw.get("to"), raw.get("to_identifier")
    if to is not None and not _text(to):
        problems.append(f"{where}: `to` is the key of an item of the bundle")
        return None
    good_ident = isinstance(ident, dict) and set(ident) <= {"kind", "value"}
    if ident is not None and not (good_ident and _text(ident.get("kind")) and _text(ident.get("value"))):
        problems.append(f'{where}: `to_identifier` is {{"kind", "value"}}')
        return None
    if (to is None) == (ident is None):
        problems.append(f"{where}: a link has either `to` (a key) or `to_identifier`")
        return None
    link: dict[str, object] = {"rel_type": raw["rel_type"], "direction": direction}
    if to is not None:
        link["to"] = to
        link["to_type"] = RECORD_TYPE
    else:
        link["to_identifier"] = ident
    return link


def parse(data: object) -> Bundle:
    """Check a bundle (decoded JSON) and turn it into records. Raises BundleError with every problem."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise BundleError(["a bundle is a JSON object with `source` and `cis`"])
    extra = sorted(set(data) - {"source", "full", "cis", "relationships"})
    if extra:
        problems.append(f"unknown fields {', '.join(extra)}")
    source = data.get("source")
    if not _text(source):
        problems.append("`source` is the code of the source of the bundle")
    full = data.get("full", False)
    if not isinstance(full, bool):
        problems.append("`full` is true or false")
    cis = data.get("cis")
    if not isinstance(cis, list) or not cis:
        problems.append("`cis` is a list with at least one item")
        cis = []
    rels = data.get("relationships", [])
    if not isinstance(rels, list):
        problems.append("`relationships` is a list")
        rels = []

    records: dict[str, dict[str, object]] = {}
    links_of: dict[str, list[dict[str, object]]] = {}
    for n, raw in enumerate(cis, start=1):
        where = f"item {n}"
        if not isinstance(raw, dict):
            problems.append(f"{where}: an item is an object")
            continue
        key = raw.get("key")
        if not _text(key) or len(str(key)) > MAX_KEY:
            problems.append(f"{where}: `key` is a text of 1 to {MAX_KEY} characters")
            continue
        where = f'item "{key}"'
        if key in records:
            problems.append(f"{where}: the key is in the bundle twice")
            continue
        extra = sorted(set(raw) - _ITEM_FIELDS)
        if extra:
            problems.append(f"{where}: unknown fields {', '.join(extra)}")
        for name in ("class", "name"):
            if not _text(raw.get(name)):
                problems.append(f"{where}: `{name}` is missing")
        for name in ("lifecycle", "organization"):
            if raw.get(name) is not None and not isinstance(raw.get(name), str):
                problems.append(f"{where}: `{name}` is a text")
        for name in ("attrs", "identifiers"):
            if raw.get(name) is not None and not isinstance(raw.get(name), dict):
                problems.append(f"{where}: `{name}` is an object")
        links_in = raw.get("links", [])
        links: list[dict[str, object]] = []
        if not isinstance(links_in, list):
            problems.append(f"{where}: `links` is a list")
        else:
            for raw_link in links_in:
                link = _link(where, raw_link, _LINK_FIELDS, problems)
                if link is not None:
                    links.append(link)
        payload = {k: raw[k] for k in _PAYLOAD_FIELDS if raw.get(k) is not None}
        links_of[str(key)] = links
        records[str(key)] = {"type": RECORD_TYPE, "key": str(key), "payload": payload, "links": links}

    for n, raw in enumerate(rels, start=1):
        where = f"relationship {n}"
        if not isinstance(raw, dict):
            problems.append(f"{where}: a relationship is an object")
            continue
        owner = links_of.get(str(raw.get("from")))
        if owner is None:
            problems.append(f'{where}: `from` names the key "{raw.get("from")}", which is not in the bundle')
            continue
        link = _link(where, raw, _RELATIONSHIP_FIELDS, problems)
        if link is not None:
            owner.append(link)

    # Links name items of the bundle.
    for key, links in links_of.items():
        if len(links) > MAX_LINKS:
            problems.append(f'item "{key}": more than {MAX_LINKS} links')
        for link in links:
            to = link.get("to")
            if to is not None and to not in records:
                problems.append(
                    f'item "{key}": the link {link["rel_type"]} goes to the key "{to}", which is not in the bundle'
                )

    if problems:
        raise BundleError(problems)
    return Bundle(source=str(source), full=full is True, records=list(records.values()), relationships=len(rels))
