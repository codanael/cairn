"""The JSON format of a query of the filter engine (ADR 0052, design section 2.1), as Pydantic models.

The API checks the shape and the size here first; the database (`cmdb.filter_*`, migration 0056) checks it again,
with the metamodel, because a stored query (a saved search, a rule) reaches it without this model. So a bad query is
refused twice. Nothing here builds SQL: the whole query goes to the database as one JSON parameter.
"""

import json
import re
import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

MAX_BYTES = 32_768
MAX_CONDITIONS = 50
MAX_GROUP_DEPTH = 5
MAX_LINK_DEPTH = 3
MAX_COUNT = 10_000
MAX_IN_VALUES = 200
MAX_COLUMNS = 30
MAX_SORT_KEYS = 3
MAX_LIMIT = 200
MAX_OFFSET = 10_000
MAX_TEXT_LENGTH = 200
MAX_TEXT_WORDS = 5
WORD_SPACE = " \t\r\n"
"""The characters that split the words of `text`, the same four as `cmdb.filter_text_words` (migration 0058)."""


def text_words(text: str | None) -> list[str]:
    """The words of a text to find, split as the database splits them: at spaces, tabs and line breaks only."""
    return [w for w in re.split(f"[{WORD_SPACE}]+", (text or "").strip(WORD_SPACE)) if w]


AT_PATTERN = r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}(:?\d{2})?)?)?$"
"""The forms of `at`, the same as `cmdb.filter_at_ok` (migration 0065)."""
AT_REFUSED = (
    "give a date (2026-06-01: the end of that day in UTC) or a date and time in ISO 8601 "
    "(2026-06-01T08:00:00+02:00; UTC without an offset)"
)


def at_time(at: str) -> datetime:
    """The time of the key `at` of a query, as the database reads it (`cmdb.filter_at`): a date alone is the end of
    that day in UTC, a time without an offset is UTC. ValueError when it is not one of the forms of AT_PATTERN or
    not a real day and time."""
    if not re.fullmatch(AT_PATTERN, at):
        raise ValueError(AT_REFUSED)
    try:
        if len(at) == 10:
            return datetime.combine(date.fromisoformat(at), time.max, tzinfo=UTC)
        value = datetime.fromisoformat(at)
    except ValueError as exc:
        raise ValueError(AT_REFUSED) from exc
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


FieldName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=130,
        pattern=r"^[a-z][a-z0-9_]*(:[a-z][a-z0-9_]*)?$",
        description="An item field (`name`, `class`, `lifecycle`, `organization`, `criticality`, `product_model`, "
        "`os_model`, `end_of_support`, `eol_status`, `created_at`, `updated_at`, `last_seen_at`, `id`), "
        "`attr:<code>` or `identifier:<kind>` (see `GET /classes/{code}/filter-fields`)",
    ),
]

ColumnName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=200,
        pattern=r"^([a-z][a-z0-9_]*(:[a-z][a-z0-9_]*)?|rel:[a-z][a-z0-9_]*:(out|in))$",
        description="A field (see `FieldName`), `contact:<role>` (the names of the people and teams with that role, "
        "joined by `; `) or `rel:<type>:out` / `rel:<type>:in` (the names of the linked items, at most 20, then "
        "`and N more`). The last two are columns only: not fields of a filter or a sort",
    ),
]

Operator = Literal[
    "eq",
    "ne",
    "lt",
    "le",
    "gt",
    "ge",
    "between",
    "in",
    "contains",
    "starts_with",
    "ends_with",
    "is_set",
    "older_than",
    "within_next",
    "in_subnet",
]
"""The operators; each field takes those of its kind (`GET /classes/{code}/filter-fields`)."""


class FieldTest(BaseModel):
    """A test on one field: `{"field": "attr:os_family", "op": "in", "value": ["linux", "unix"]}`."""

    model_config = ConfigDict(extra="forbid")
    field: FieldName
    op: Operator
    value: JsonValue = Field(
        default=None,
        description="A value of the type of the field; a list for `in` (1 to 200 values) and `between` (2 values); "
        "an ISO 8601 duration (`P30D`) for `older_than` and `within_next`; true or false (default true) for "
        "`is_set`",
    )
    subtree: StrictBool | None = Field(
        default=None, description="For `organization` only: also the organizations below it, at any depth"
    )


class AndGroup(BaseModel):
    """True when every condition of the list is true."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    and_: list[Condition] = Field(alias="and", min_length=1, max_length=MAX_CONDITIONS)


class OrGroup(BaseModel):
    """True when one condition of the list is true."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    or_: list[Condition] = Field(alias="or", min_length=1, max_length=MAX_CONDITIONS)


class NotGroup(BaseModel):
    """True when the condition is false. A test on a field that is not set is false, so its `not` is true."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    not_: Condition = Field(alias="not")


Code = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")]


class LinkCount(BaseModel):
    """How many relationships the item must have: `{"op": "ge", "value": 2}`; `{"op": "eq", "value": 0}` for none."""

    model_config = ConfigDict(extra="forbid")
    op: Literal["eq", "ne", "lt", "le", "gt", "ge"]
    value: StrictInt = Field(ge=0, le=MAX_COUNT)


class LinkTest(BaseModel):
    """True when the item has relationships of a type whose item at the other end matches `where` and whose own
    attributes match `link`: `{"rel": "runs_on", "direction": "in", "where": {...}}`. Without `count`: at least one.
    Link tests nest 3 levels deep at most."""

    model_config = ConfigDict(extra="forbid")
    rel: Code = Field(description="The code of a relationship type")
    direction: Literal["out", "in"] | None = Field(
        default=None,
        description="`out`: the item is the source (it `runs_on` something); `in`: the item is the target. Not "
        "needed for a symmetric type, which looks at both ends",
    )
    where: Condition | None = Field(default=None, description="A filter on the item at the other end")
    link: Condition | None = Field(
        default=None, description="A filter on the attributes of the relationship (`attr:<code>` and groups only)"
    )
    count: LinkCount | None = Field(default=None, description="Compare the number of such relationships")


class ContactTest(BaseModel):
    """True when a person or a team has a role on the item: `{"contact": "owner", "party": "<id>"}`. With `"party":
    "me"`: the signed-in person or one of their teams (nothing for a caller who is no person of Cairn)."""

    model_config = ConfigDict(extra="forbid")
    contact: Code = Field(description="The code of a contact role (`owner`, `support_team`...)")
    party: uuid.UUID | Literal["me"] | None = Field(
        default=None,
        description="The person or team; `me`: the signed-in person and their teams; without it, any contact",
    )
    members: StrictBool | None = Field(
        default=None, description="With a team as `party`: a person of the team who has the role matches too"
    )


type Condition = FieldTest | AndGroup | OrGroup | NotGroup | LinkTest | ContactTest


class SortKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: FieldName
    dir: Literal["asc", "desc"] = "asc"


_IN_LINK = "a filter on the link tests attributes of the relationship only (attr:<code>)"


def _shape(node: Condition, groups: int, links: int = 0) -> int:
    """The number of conditions in `node` (groups, link tests and their count count, as the JSON objects the database
    counts); raises when groups or link tests nest too deep or a list is too long."""
    if isinstance(node, FieldTest):
        if node.op == "in" and isinstance(node.value, list) and len(node.value) > MAX_IN_VALUES:
            raise ValueError(f"the value of in is a list of {MAX_IN_VALUES} values at most")
        return 1
    if isinstance(node, (LinkTest, ContactTest)) and links > MAX_LINK_DEPTH:
        raise ValueError(_IN_LINK)
    if isinstance(node, ContactTest):
        return 1
    if isinstance(node, LinkTest):
        if links >= MAX_LINK_DEPTH:
            raise ValueError(f"link tests may be nested {MAX_LINK_DEPTH} levels deep at most")
        inner = 1 + (node.count is not None)
        if node.where is not None:
            inner += _shape(node.where, groups, links + 1)
        if node.link is not None:
            inner += _shape(node.link, groups, MAX_LINK_DEPTH + 1)  # no link or contact test inside `link`
        return inner
    if groups >= MAX_GROUP_DEPTH:
        raise ValueError(f"groups may be nested {MAX_GROUP_DEPTH} levels deep at most")
    if isinstance(node, NotGroup):
        return 1 + _shape(node.not_, groups + 1, links)
    children = node.and_ if isinstance(node, AndGroup) else node.or_
    return 1 + sum(_shape(child, groups + 1, links) for child in children)


TEXT_REFUSED = "a text of the query holds a NUL character or a broken Unicode character"


def texts_ok(value: object) -> bool:
    """False when a text of the value (a key or a string, at any depth) holds a NUL or a lone surrogate: PostgreSQL
    cannot hold them in `jsonb`, so the query would stop in the database. The API checks it after the model, with an
    answer that does not repeat the input (a lone surrogate cannot be written in a JSON answer)."""
    if isinstance(value, str):
        if "\x00" in value:
            return False
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True
    if isinstance(value, dict):
        return all(texts_ok(k) and texts_ok(v) for k, v in value.items())
    if isinstance(value, list):
        return all(texts_ok(v) for v in value)
    return True


class SearchQuery(BaseModel):
    """A query (format version 1): the class, the filter, the columns, the sort order and the options."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    v: Literal[1] = Field(default=1, description="Version of the format")
    class_: str | None = Field(
        default=None,
        alias="class",
        max_length=100,
        description="A class code; its subclasses are included. Without it: every class",
    )
    where: Condition | None = Field(default=None, description="The filter: a field test, or a group of conditions")
    text: str | None = Field(
        default=None,
        max_length=MAX_TEXT_LENGTH,
        description="Words to find (at most 5, split at spaces): an item matches when each word is a part of its "
        "name, of a text or number value of its attributes, or of one of its identifiers. Case is ignored; `%` and "
        "`_` are plain characters. A blank text finds every item",
    )
    columns: list[ColumnName] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_COLUMNS,
        description="The fields to show, in order (also `contact:<role>` and `rel:<type>:<direction>`). Default: "
        "name, class, lifecycle, organization, criticality, eol_status",
    )
    sort: list[SortKey] | None = Field(
        default=None, max_length=MAX_SORT_KEYS, description="Up to 3 sort keys; empty values last. Default: name"
    )
    include_obsolete: StrictBool = Field(
        default=False, description="Also the items in an obsolete lifecycle state (Retired, Disposed; ADR 0027)"
    )
    at: str | None = Field(
        default=None,
        max_length=40,
        description="Answer as the CMDB was at this time, read from history (ADR 0057): a date (`2026-06-01`, the "
        "end of that day in UTC) or a date and time in ISO 8601 (`2026-06-01T08:00:00+02:00`; UTC without an "
        "offset). Null or missing: now. A time in the future gives the CMDB as it is now. Not available with a "
        "date: contact tests and `contact:<role>` columns, and the field `last_seen_at` (refused with 422). "
        "`end_of_support`, `eol_status` and the names of organizations, models and classes are those of today",
    )

    @field_validator("at")
    @classmethod
    def at_is_a_time(cls, value: str | None) -> str | None:
        """`at` must be a date or a date and time the database reads the same way (`cmdb.filter_at_ok`)."""
        if value is not None:
            at_time(value)
        return value

    @model_validator(mode="after")
    def limits(self) -> SearchQuery:
        """The cost guards of the shape: conditions, depth of groups, values of `in`, size (ADR 0052)."""
        if self.where is not None and _shape(self.where, 0) > MAX_CONDITIONS:
            raise ValueError(f"a query has {MAX_CONDITIONS} conditions at most")
        if len(text_words(self.text)) > MAX_TEXT_WORDS:
            raise ValueError(f"a text to find has {MAX_TEXT_WORDS} words at most")
        if len(json.dumps(self.document()).encode()) > MAX_BYTES:
            raise ValueError("the query is larger than 32 kB")
        return self

    def document(self) -> dict[str, JsonValue]:
        """The query as the database reads it: only the keys that were given."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)
