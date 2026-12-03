"""Field allowlist for list writes, read from a records schema (the funnel's ``lists.json``).

When MCPSP_LIST_WRITE_SCHEMA_PATH is set, the list write tools accept only lists and columns in
the schema, with values of the column's type, checked before any Graph call:

* lists: each ``lists[].title``
* columns: each ``fields[].name`` (``planned`` ones included), plus ``RecordId``, ``CreatedUtc`` and
  ``UpdatedUtc`` unless the list sets ``standardFields: false``
* ``Title`` only where the schema lists it (``builtin: true``)
* values: Text <= 255 chars, Note <= 63,999, Number (not bool), Boolean, DateTime (ISO 8601 UTC
  ending in Z), Choice (exact match); null clears a value, except on ``required`` columns

Error messages name the column, never its value: these lists hold personal data.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..graph.errors import InvalidInputError

BUNDLED_DIR = Path(__file__).resolve().parent.parent / "schemas"
TYPES = frozenset({"Text", "Note", "Number", "Boolean", "DateTime", "Choice"})
MAX_TEXT = 255
MAX_NOTE = 63_999
MAX_FIELDS = 60
_ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,7})?)?Z$")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str
    choices: tuple[str, ...] = ()
    required: bool = False
    unique: bool = False
    indexed: bool = False


_STANDARD = (
    FieldSpec("RecordId", "Text", unique=True, indexed=True),
    FieldSpec("CreatedUtc", "DateTime"),
    FieldSpec("UpdatedUtc", "DateTime"),
)


@dataclass(frozen=True)
class ListSpec:
    title: str
    hidden: bool
    fields: dict[str, FieldSpec]

    @property
    def unique_fields(self) -> list[str]:
        return [f.name for f in self.fields.values() if f.unique]

    @property
    def indexed_fields(self) -> set[str]:
        return {f.name for f in self.fields.values() if f.indexed or f.unique}


def resolve_path(value: str) -> Path:
    """A file path, or the name of a schema bundled with the server (e.g. academy-records-schema.json)."""
    path = Path(value)
    if path.is_file():
        return path
    bundled = BUNDLED_DIR / value
    if path.name == value and bundled.is_file():
        return bundled
    raise ValueError(f"records schema not found: {value}")


class RecordsSchema:
    def __init__(self, version: str, lists: list[ListSpec]) -> None:
        self.version = version
        self.lists = {spec.title.lower(): spec for spec in lists}

    @classmethod
    def load(cls, value: str) -> RecordsSchema:
        path = resolve_path(value)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"records schema {path.name} is not valid JSON: {exc}") from exc
        return cls.parse(data)

    @classmethod
    def parse(cls, data: dict[str, Any]) -> RecordsSchema:
        version = str(data.get("schemaVersion") or "")
        if not version:
            raise ValueError("records schema has no schemaVersion")
        specs: list[ListSpec] = []
        for raw in data.get("lists") or []:
            title = raw.get("title")
            if not isinstance(title, str) or not title:
                raise ValueError("records schema: every list needs a title")
            fields: dict[str, FieldSpec] = {}
            for f in raw.get("fields") or []:
                name, kind = f.get("name"), f.get("type")
                if not isinstance(name, str) or kind not in TYPES:
                    raise ValueError(f"records schema: {title}: bad field {name!r} (type {kind!r})")
                choices = tuple(f.get("choices") or ())
                if kind == "Choice" and not choices:
                    raise ValueError(f"records schema: {title}.{name}: a Choice needs choices")
                fields[name] = FieldSpec(
                    name=name,
                    type=kind,
                    choices=choices,
                    required=bool(f.get("required")),
                    unique=bool(f.get("unique")),
                    indexed=bool(f.get("indexed")),
                )
            if raw.get("standardFields", True) is not False:
                for std in _STANDARD:
                    fields.setdefault(std.name, std)
            specs.append(ListSpec(title=title, hidden=bool(raw.get("hidden")), fields=fields))
        if not specs:
            raise ValueError("records schema has no lists")
        return cls(version, specs)

    def list_spec(self, list_ref: str) -> ListSpec:
        spec = self.lists.get((list_ref or "").strip().lower())
        if spec is None:
            raise InvalidInputError(
                f"List '{list_ref}' is not in the records schema. Pass the list title, e.g. "
                f"'{next(iter(self.lists.values())).title}'."
            )
        return spec

    def validate(self, list_ref: str, fields: dict[str, Any] | None, *, creating: bool) -> ListSpec:
        spec = self.list_spec(list_ref)
        if not isinstance(fields, dict) or not fields:
            raise InvalidInputError("fields must be a non-empty object of column internal name -> value")
        if len(fields) > MAX_FIELDS:
            raise InvalidInputError(f"at most {MAX_FIELDS} fields per call")
        for name, value in fields.items():
            if not isinstance(name, str) or "@" in name or "." in name:
                raise InvalidInputError(f"Field {str(name)[:80]!r} is a system or annotation field")
            col = spec.fields.get(name)
            if col is None:
                raise InvalidInputError(f"Field '{name[:80]}' is not a column of '{spec.title}'")
            _check_value(spec.title, col, value)
        if creating:
            missing = [f.name for f in spec.fields.values() if f.required and f.name not in fields]
            if missing:
                raise InvalidInputError(f"'{spec.title}' needs: {', '.join(missing)}")
        return spec


def _check_value(list_title: str, col: FieldSpec, value: Any) -> None:
    where = f"{list_title}.{col.name}"
    if value is None:
        if col.required:
            raise InvalidInputError(f"{where} is required and cannot be cleared")
        return
    ok = True
    if col.type in {"Text", "Note"}:
        limit = MAX_TEXT if col.type == "Text" else MAX_NOTE
        ok = isinstance(value, str)
        if ok and len(value) > limit:
            raise InvalidInputError(f"{where}: text longer than {limit} characters")
    elif col.type == "Number":
        ok = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    elif col.type == "Boolean":
        ok = isinstance(value, bool)
    elif col.type == "DateTime":
        ok = isinstance(value, str) and bool(_ISO_UTC.match(value)) and _parses(value)
        if not ok:
            raise InvalidInputError(f"{where}: expected an ISO 8601 UTC date ending in Z")
    elif col.type == "Choice":
        if not isinstance(value, str) or value not in col.choices:
            raise InvalidInputError(f"{where}: must be one of {', '.join(col.choices)}")
    if not ok:
        raise InvalidInputError(f"{where}: expected a {col.type} value")


def _parses(value: str) -> bool:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True
