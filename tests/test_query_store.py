import pytest

from app.database.query_store import QueryError, QueryLoader

loader = QueryLoader()


def test_compile_named_parameters() -> None:
    sql, params = loader.compile_sql("WHERE a = :a AND b = :b_2 OR a2 = :a::int AND m = '{}'::jsonb AND t = '10:30'")
    assert sql == "WHERE a = %(a)s AND b = %(b_2)s OR a2 = %(a)s::int AND m = '{}'::jsonb AND t = '10:30'"
    assert params == ("a", "b_2")


def test_named_arguments_with_arrow_syntax() -> None:
    sql, params = loader.compile_sql("fn(p_x => :x, p_y => :y)")
    assert sql == "fn(p_x => %(x)s, p_y => %(y)s)"
    assert params == ("x", "y")


def test_literal_percent_is_escaped_for_psycopg() -> None:
    sql, params = loader.compile_sql("WHERE name LIKE 'a%' AND x = :x")
    assert sql == "WHERE name LIKE 'a%%' AND x = %(x)s"
    assert params == ("x",)


def test_bind_requires_exact_parameters() -> None:
    query = next(iter(loader.parse_file("t", "q:\n  sql: SELECT :a, :b\n")))
    assert query.name == "t.q"
    assert query.bind({"b": 2, "a": 1}) == {"a": 1, "b": 2}
    with pytest.raises(QueryError, match="missing parameters"):
        query.bind({"a": 1})
    with pytest.raises(QueryError, match="unexpected"):
        query.bind({"a": 1, "b": 2, "c": 3})


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("q:\n  sql: SELECT 1\nq:\n  sql: SELECT 2\n", "duplicate key"),
        ("q:\n  query: SELECT 1\n", "unknown fields"),
        ("q:\n  sql: '  '\n", "non-empty"),
        ("BadName:\n  sql: SELECT 1\n", "snake_case"),
        ("- SELECT 1\n", "top level"),
        ("q: SELECT 1\n", "expected a mapping"),
    ],
)
def test_malformed_files_are_refused(text: str, error: str) -> None:
    with pytest.raises(QueryError, match=error):
        list(loader.parse_file("t", text))


def test_project_queries_load() -> None:
    store = loader.load()
    assert {"health.ping", "devices.upsert_device", "scans.verify_scan", "session.configure_session"} <= set(store.names())
    verify = store.get("scans.verify_scan")
    assert verify.params[:2] == ("device_id", "ip_network") and len(verify.params) == 17
    assert "%(timezone)s" in verify.sql and ":" not in verify.sql.replace("::", "")
    with pytest.raises(QueryError, match="unknown query"):
        store.get("scans.nope")
