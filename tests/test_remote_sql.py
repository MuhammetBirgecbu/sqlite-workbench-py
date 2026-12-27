"""Splitting and classifying SQL typed for PostgreSQL and MySQL/MariaDB."""

from __future__ import annotations

import pytest

from sqlite_workbench.core.database import ReadOnlyError
from sqlite_workbench.core.dialects import MYSQL_DIALECT, POSTGRES_DIALECT
from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.remote import RemoteDatabase, is_remote_write_sql
from sqlite_workbench.core.sqlutils import split_statements, statement_at
from test_remote_fake import FakeDriver


def _split(script: str, dialect: str) -> list[str]:
    statements = split_statements(script, dialect)
    for statement in statements:  # positions are used to highlight errors in the editor
        assert script[statement.start:statement.end] == statement.text
    return [s.text for s in statements]


def _connect(kind: str = "postgresql", read_only: bool = False) -> tuple[RemoteDatabase, FakeDriver]:
    mysql = kind == "mysql"
    drv = FakeDriver(dialect=MYSQL_DIALECT if mysql else POSTGRES_DIALECT,
                     supports_schemas=not mysql, ddl_auto_commits=mysql)
    db = RemoteDatabase()
    db.connect(ConnectParams(kind=kind, database="shop", user="u", read_only=read_only), driver=drv)
    return db, drv


@pytest.mark.parametrize(("script", "expected"), [
    (r"INSERT INTO b VALUES ('O\'Reilly; Python'); SELECT 1;",
     [r"INSERT INTO b VALUES ('O\'Reilly; Python');", "SELECT 1;"]),
    (r'SELECT "a\";b"; SELECT 2', [r'SELECT "a\";b";', "SELECT 2"]),
    ("SELECT 'it''s; ok'; SELECT `a;b`;", ["SELECT 'it''s; ok';", "SELECT `a;b`;"]),
    ("SELECT 1; # note; more\nSELECT 2;", ["SELECT 1;", "# note; more\nSELECT 2;"]),
    ("SELECT 5--3; SELECT 2;", ["SELECT 5--3;", "SELECT 2;"]),
    ("SELECT 1; -- end; of\n /* a; b */ ;", ["SELECT 1;"]),
    ("CREATE TRIGGER t BEFORE INSERT ON a FOR EACH ROW BEGIN IF NEW.x THEN SET NEW.y = 1; END IF; "
     "SET NEW.z = CASE WHEN 1 THEN 2 END; END; SELECT 1;",
     ["CREATE TRIGGER t BEFORE INSERT ON a FOR EACH ROW BEGIN IF NEW.x THEN SET NEW.y = 1; END IF; "
      "SET NEW.z = CASE WHEN 1 THEN 2 END; END;", "SELECT 1;"]),
    ("BEGIN; INSERT INTO t VALUES (1); COMMIT;", ["BEGIN;", "INSERT INTO t VALUES (1);", "COMMIT;"]),
])
def test_split_mysql(script: str, expected: list[str]) -> None:
    assert _split(script, "mysql") == expected


@pytest.mark.parametrize(("script", "expected"), [
    ("CREATE FUNCTION f() RETURNS int AS $$ BEGIN x := 1; RETURN x; END; $$ LANGUAGE plpgsql; SELECT 1;",
     ["CREATE FUNCTION f() RETURNS int AS $$ BEGIN x := 1; RETURN x; END; $$ LANGUAGE plpgsql;", "SELECT 1;"]),
    ("DO $body$ BEGIN PERFORM '$$;'; END $body$; SELECT 1", ["DO $body$ BEGIN PERFORM '$$;'; END $body$;", "SELECT 1"]),
    ("SELECT $1; SELECT a$b$c FROM t;", ["SELECT $1;", "SELECT a$b$c FROM t;"]),
    ("SELECT 'C:\\'; SELECT 2;", ["SELECT 'C:\\';", "SELECT 2;"]),       # no backslash escapes...
    (r"SELECT E'it\'s; ok'; SELECT 2;", [r"SELECT E'it\'s; ok';", "SELECT 2;"]),  # ...except in E''
    ("SELECT 1 /* a /* b; */ c; */; SELECT 2;", ["SELECT 1 /* a /* b; */ c; */;", "SELECT 2;"]),
    ('SELECT "a;b" # 1; SELECT 2;', ['SELECT "a;b" # 1;', "SELECT 2;"]),
    ("SELECT CASE WHEN true THEN 1 END; SELECT 2;", ["SELECT CASE WHEN true THEN 1 END;", "SELECT 2;"]),
])
def test_split_postgresql(script: str, expected: list[str]) -> None:
    assert _split(script, "postgresql") == expected


def test_statement_at_and_script_use_the_engine_rules() -> None:
    script = r"INSERT INTO t VALUES ('a\'; b'); SELECT 2;"
    assert statement_at(script, 3, "mysql").text == r"INSERT INTO t VALUES ('a\'; b');"
    db, drv = _connect("mysql")
    assert [r.ok for r in execute_script(db, script)] == [True, True]
    assert r"INSERT INTO t VALUES ('a\'; b');" in drv.history


@pytest.mark.parametrize(("sql", "dialect", "expected"), [
    ("EXPLAIN DELETE FROM t", "postgresql", False),
    ("EXPLAIN SELECT 1", "postgresql", False),
    ("EXPLAIN ANALYZE SELECT * FROM t", "postgresql", False),
    ("EXPLAIN ANALYZE DELETE FROM t", "postgresql", True),
    ("explain (analyze, buffers, format json) update t set a = 1", "postgresql", True),
    ("EXPLAIN ANALYZE WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", "postgresql", True),
    ("EXPLAIN ANALYZE CREATE TABLE x AS SELECT 1", "postgresql", True),
    ("SELECT * INTO backup FROM t", "postgresql", True),
    ("WITH q AS (SELECT 1) SELECT * INTO backup FROM q", "postgresql", True),
    ("SELECT 'insert into x' AS \"into\"", "postgresql", False),
    ("SELECT $$ into $$", "postgresql", False),
    ("(SELECT 1) UNION (SELECT 2)", "postgresql", False),
    ("SELECT id INTO @last FROM t", "mysql", False),
    ("SELECT * FROM t INTO OUTFILE '/tmp/x'", "mysql", True),
    (r"SELECT 'it\'s into outfile'", "mysql", False),
    ("# cleanup\nDELETE FROM t", "mysql", True),
    ("/*!40000 DELETE FROM t */", "mysql", True),
    ("SHOW TABLES", "mysql", False),
    ("# only a comment", "mysql", False),
])
def test_write_detection(sql: str, dialect: str, expected: bool) -> None:
    assert is_remote_write_sql(sql, dialect) is expected


@pytest.mark.parametrize("sql", ["EXPLAIN ANALYZE DELETE FROM t", "SELECT * INTO backup FROM t"])
def test_hidden_writes_can_be_reverted_and_respect_read_only(sql: str) -> None:
    db, drv = _connect()
    db.execute(sql)
    assert drv.history.index("BEGIN") < drv.history.index(sql)
    assert db.has_unsaved_changes
    db.rollback()
    assert drv.history[-1] == "ROLLBACK"

    db, drv = _connect(read_only=True)
    with pytest.raises(ReadOnlyError):
        db.execute(sql)
    assert sql not in drv.history


def test_commented_mysql_write_opens_a_transaction() -> None:
    db, _drv = _connect("mysql")
    db.execute("# cleanup\nDELETE FROM t")
    assert db.has_unsaved_changes


def test_sql_ascii_postgres_is_read_as_utf8(monkeypatch):
    """A SQL_ASCII server must not hand table names over as bytes."""
    import psycopg
    from sqlite_workbench.core.drivers.base import ConnectParams
    from sqlite_workbench.core.drivers.postgres import PostgresDriver

    loaders, commands = {}, []

    class Connection:
        closed = False
        cursor_factory = psycopg.Cursor
        info = property(lambda self: self)
        adapters = property(lambda self: self)
        register_loader = staticmethod(loaders.__setitem__)
        close = lambda self: None

        def __init__(self, encoding):
            self.encoding = encoding

        def parameter_status(self, name):
            return self.encoding if name == "server_encoding" else None

        def execute(self, sql):
            commands.append(sql)

    ascii_db, utf8_db = Connection("SQL_ASCII"), Connection("UTF8")
    monkeypatch.setattr(psycopg, "connect", lambda **options: {"eski": ascii_db}.get(options["dbname"], utf8_db))
    PostgresDriver().connect(ConnectParams("postgresql", user="postgres", database="yeni"))
    assert not loaders and utf8_db.cursor_factory is psycopg.Cursor
    PostgresDriver().connect(ConnectParams("postgresql", user="postgres", database="eski"))
    assert "SET client_encoding TO SQL_ASCII" in commands
    load = loaders["name"](0).load
    assert load("Yaşar".encode()) == "Yaşar"
    assert load(b"\xdeen") == "\\xdeen"
