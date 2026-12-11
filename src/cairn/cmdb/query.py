"""The JSON format of a query of the filter engine (ADR 0052, design section 2.1), as Pydantic models.

The API checks the shape and the size here first; the database (`cmdb.filter_*`, migration 0056) checks it again,
with the metamodel, because a stored query (a saved search, a rule) reaches it without this model. So a bad query is
refused twice. Nothing here builds SQL: the whole query goes to the database as one JSON parameter.
"""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, model_validator

MAX_BYTES = 32_768
MAX_CONDITIONS = 50
MAX_GROUP_DEPTH = 5
MAX_IN_VALUES = 200
MAX_COLUMNS = 30
MAX_SORT_KEYS = 3
MAX_LIMIT = 200
MAX_OFFSET = 10_000

FieldName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=130,
        pattern=r"^[a-z][a-z0-9_]*(:[a-z][a-z0-9_]*)?$",
        description="An item field (`name`, `class`, `lifecycle`, `organization`, `criticality`, `product_model`, "
        "`os_model`, `end_of_support`, `eol_status`, `created_at`, `updated_at`, `last_seen_at`, `id`) or "
        "`attr:<code>` (see `GET /classes/{code}/filter-fields`)",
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


type Condition = FieldTest | AndGroup | OrGroup | NotGroup


class SortKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: FieldName
    dir: Literal["asc", "desc"] = "asc"


def _shape(node: Condition, groups: int) -> int:
    """The number of conditions in `node` (groups count); raises when groups nest too deep or a list is too long."""
    if isinstance(node, FieldTest):
        if node.op == "in" and isinstance(node.value, list) and len(node.value) > MAX_IN_VALUES:
            raise ValueError(f"the value of in is a list of {MAX_IN_VALUES} values at most")
        return 1
    if groups >= MAX_GROUP_DEPTH:
        raise ValueError(f"groups may be nested {MAX_GROUP_DEPTH} levels deep at most")
    if isinstance(node, NotGroup):
        return 1 + _shape(node.not_, groups + 1)
    children = node.and_ if isinstance(node, AndGroup) else node.or_
    return 1 + sum(_shape(child, groups + 1) for child in children)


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
    columns: list[FieldName] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_COLUMNS,
        description="The fields to show, in order. Default: name, class, lifecycle, organization, criticality, "
        "eol_status",
    )
    sort: list[SortKey] | None = Field(
        default=None, max_length=MAX_SORT_KEYS, description="Up to 3 sort keys; empty values last. Default: name"
    )
    include_obsolete: StrictBool = Field(
        default=False, description="Also the items in an obsolete lifecycle state (Retired, Disposed; ADR 0027)"
    )

    @model_validator(mode="after")
    def limits(self) -> SearchQuery:
        """The cost guards of the shape: conditions, depth of groups, values of `in`, size (ADR 0052)."""
        if self.where is not None and _shape(self.where, 0) > MAX_CONDITIONS:
            raise ValueError(f"a query has {MAX_CONDITIONS} conditions at most")
        if len(json.dumps(self.document()).encode()) > MAX_BYTES:
            raise ValueError("the query is larger than 32 kB")
        return self

    def document(self) -> dict[str, JsonValue]:
        """The query as the database reads it: only the keys that were given."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)
