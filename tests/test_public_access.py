"""What someone on the internet can reach in the database: one function, and nothing else (D31)."""

import psycopg
import pytest
from psycopg import sql

# Anyone can become `authenticated` by signing up, so it is as public as `anon`.
PUBLIC_ROLES = ("anon", "authenticated")
OUR_SCHEMAS = ["musttry", "public"]


@pytest.fixture
def refused(database_url, live_spot):
    """Run one statement as a visitor, and say whether the database refused it."""

    def attempt(role, statement):
        with psycopg.connect(database_url) as conn:
            conn.execute(sql.SQL("set role {}").format(sql.Identifier(role)))
            try:
                conn.execute(statement)
            except psycopg.errors.InsufficientPrivilege:
                return True
            except psycopg.Error:
                return False  # it got in, and failed for another reason
            finally:
                conn.rollback()
            return False

    return attempt


@pytest.mark.parametrize("role", PUBLIC_ROLES)
def test_a_visitor_can_touch_no_table(refused, query, role):
    tables = query(
        "select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = relnamespace"
        " where n.nspname = any(%s) and c.relkind in ('r', 'p', 'v', 'm', 'f')",
        OUR_SCHEMAS,
    )
    assert ("musttry", "raw_notes") in tables
    attempts = ("select * from {}", "insert into {} default values", "delete from {}")
    # A right to one column, or to update, would not show up in those attempts.
    granted = query(
        "select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = relnamespace"
        " where n.nspname = any(%(schemas)s) and has_schema_privilege(%(role)s, n.oid, 'usage')"
        " and case when c.relkind = 'S'"
        " then has_sequence_privilege(%(role)s, c.oid, 'usage, select, update')"
        " when c.relkind in ('r', 'p', 'v', 'm', 'f') then"
        " has_any_column_privilege(%(role)s, c.oid, 'select, insert, update, references')"
        " or has_table_privilege(%(role)s, c.oid, 'delete, truncate, trigger') end",
        schemas=OUR_SCHEMAS,
        role=role,
    )

    allowed = [
        (*table, attempt)
        for table in tables
        for attempt in attempts
        if not refused(role, sql.SQL(attempt).format(sql.Identifier(*table)))
    ]
    assert (allowed, granted) == ([], [])


@pytest.mark.parametrize(
    ("role", "expected"), [("anon", ["public.nearest_spots"]), ("authenticated", [])]
)
def test_a_visitor_can_call_only_the_nearest_spots(refused, query, role, expected):
    functions = query(
        "select n.nspname, p.proname, p.proargtypes::regtype[]::text[]"
        " from pg_proc p join pg_namespace n on n.oid = pronamespace"
        " where n.nspname = any(%s) and p.prokind = 'f'",
        OUR_SCHEMAS,
    )
    assert len(functions) > 10

    allowed = [
        f"{schema}.{name}"
        for schema, name, types in functions
        if not refused(
            role,
            sql.SQL("select {}({})").format(
                sql.Identifier(schema, name),
                sql.SQL(", ").join(sql.SQL("null::" + kind) for kind in types),
            ),
        )
    ]
    assert allowed == expected
