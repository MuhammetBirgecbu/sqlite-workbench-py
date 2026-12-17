"""Tests for quoting, literals and the statement splitter."""

from __future__ import annotations

from sqlite_workbench.core.sqlutils import (
    first_keyword,
    quote_identifier,
    quote_literal,
    split_statements,
    statement_at,
    unquote_identifier,
)


def test_quote_identifier_escapes_quotes() -> None:
    assert quote_identifier('my "col"') == '"my ""col"""'
    assert unquote_identifier(quote_identifier('my "col"')) == 'my "col"'
    assert unquote_identifier("[name]") == "name"


def test_quote_literal() -> None:
    assert quote_literal(None) == "NULL"
    assert quote_literal(5) == "5"
    assert quote_literal(1.5) == "1.5"
    assert quote_literal("it's") == "'it''s'"
    assert quote_literal(b"\x01\xff") == "X'01FF'"


def test_split_respects_strings_and_comments() -> None:
    script = "SELECT ';'; -- a ; comment\nSELECT 2 /* ; */;"
    texts = [s.text for s in split_statements(script)]
    assert texts == ["SELECT ';';", "-- a ; comment\nSELECT 2 /* ; */;"]


def test_split_keeps_trigger_body_together() -> None:
    script = (
        "CREATE TRIGGER t AFTER INSERT ON a BEGIN INSERT INTO b VALUES (1); "
        "INSERT INTO b VALUES (2); END; SELECT 1"
    )
    statements = split_statements(script)
    assert len(statements) == 2
    assert statements[0].text.endswith("END;")
    assert statements[1].text == "SELECT 1"


def test_split_ignores_empty_statements() -> None:
    assert split_statements("  ;; -- only a comment\n") == []


def test_statement_at_cursor() -> None:
    script = "SELECT 1;\nSELECT 2;\nSELECT 3;"
    position = script.index("2")
    assert statement_at(script, position).text == "SELECT 2;"


def test_first_keyword_skips_comments() -> None:
    assert first_keyword("/* x */ -- y\n  insert into t values (1)") == "INSERT"
