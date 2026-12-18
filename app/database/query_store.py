"""Loads the SQL statements kept in the YAML files of app/queries.

This package never contains SQL text. Repositories ask the store for a query by
name ("<file>.<key>", e.g. "scans.verify_scan"). QueryLoader turns each query's
:name parameters into psycopg's %(name)s form once, at startup, so no parsing
happens while a request is being served. See app/queries/__init__.py for the
file format.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from typing import Any

import yaml

QUERY_PACKAGE = "app.queries"


class QueryError(Exception):
    """A query file is malformed, a query name is unknown, or parameters do not match."""


@dataclass(frozen=True, slots=True)
class Query:
    name: str
    sql: str  # psycopg form: %(name)s, with a literal % written as %%
    params: tuple[str, ...]  # parameter names in order of first use
    description: str = ""

    def bind(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Named values for psycopg; every parameter is required, extras are refused."""
        if set(values) != set(self.params):
            missing = [p for p in self.params if p not in values]
            unexpected = sorted(set(values) - set(self.params))
            raise QueryError(f"{self.name}: missing parameters {missing}, unexpected {unexpected}")
        return dict(values)


class QueryStore:
    """All named queries, loaded once at startup by QueryLoader."""

    def __init__(self, queries: Mapping[str, Query]) -> None:
        self._queries = dict(queries)

    def get(self, name: str) -> Query:
        try:
            return self._queries[name]
        except KeyError:
            raise QueryError(f"unknown query {name!r}") from None

    def names(self) -> list[str]:
        return sorted(self._queries)

    def __len__(self) -> int:
        return len(self._queries)


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys (PyYAML would silently keep the last one)."""

    def construct_unique_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise QueryError(f"duplicate key {key!r} on line {key_node.start_mark.line + 1}")
            seen.add(key)
        return self.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _UniqueKeyLoader.construct_unique_mapping
)


class QueryLoader:
    """Reads, checks and compiles every YAML file of the queries package."""

    _PARAM = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
    _KEY = re.compile(r"^[a-z][a-z0-9_]*$")
    _ALLOWED_FIELDS = frozenset({"sql", "description"})

    def __init__(self, package: str = QUERY_PACKAGE) -> None:
        self._package = package

    def load(self) -> QueryStore:
        queries: dict[str, Query] = {}
        files = sorted(
            (f for f in resources.files(self._package).iterdir() if f.name.endswith((".yaml", ".yml"))),
            key=lambda f: f.name,
        )
        for file in files:
            area = file.name.rsplit(".", 1)[0]
            for query in self.parse_file(area, file.read_text(encoding="utf-8")):
                if query.name in queries:
                    raise QueryError(f"query {query.name} is defined twice")
                queries[query.name] = query
        return QueryStore(queries)

    def parse_file(self, area: str, text: str) -> list[Query]:
        """Parse one YAML file; `area` is the file name without extension."""
        if not self._KEY.match(area):
            raise QueryError(f"query file name {area!r} must be lowercase snake_case")
        data = yaml.load(text, Loader=_UniqueKeyLoader) or {}  # noqa: S506 - SafeLoader subclass
        if not isinstance(data, dict):
            raise QueryError(f"{area}: top level must be a mapping of query names")
        return [self._parse_entry(area, key, entry) for key, entry in data.items()]

    def compile_sql(self, text: str) -> tuple[str, tuple[str, ...]]:
        """Replace :name parameters with %(name)s and return the SQL and the parameter names.

        A literal % (e.g. in LIKE 'a%') is doubled, because psycopg reads % as a placeholder.
        """
        order: list[str] = []

        def to_placeholder(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in order:
                order.append(name)
            return f"%({name})s"

        return self._PARAM.sub(to_placeholder, text.replace("%", "%%")), tuple(order)

    def _parse_entry(self, area: str, key: Any, entry: Any) -> Query:
        name = f"{area}.{key}"
        if not isinstance(key, str) or not self._KEY.match(key):
            raise QueryError(f"{name}: query key must be lowercase snake_case")
        if not isinstance(entry, dict):
            raise QueryError(f"{name}: expected a mapping with 'sql' (and optional 'description')")
        unknown = set(entry) - self._ALLOWED_FIELDS
        if unknown:
            raise QueryError(f"{name}: unknown fields {sorted(unknown)}")
        sql = entry.get("sql")
        if not isinstance(sql, str) or not sql.strip():
            raise QueryError(f"{name}: 'sql' must be non-empty text")
        compiled, params = self.compile_sql(sql.strip())
        return Query(name=name, sql=compiled, params=params, description=str(entry.get("description", "")).strip())
