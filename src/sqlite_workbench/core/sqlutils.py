"""Small SQL helpers: quoting, literals, statement splitting and tokenizing."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

SQLITE_KEYWORDS: tuple[str, ...] = (
    "ABORT", "ACTION", "ADD", "AFTER", "ALL", "ALTER", "ALWAYS", "ANALYZE", "AND", "AS", "ASC",
    "ATTACH", "AUTOINCREMENT", "BEFORE", "BEGIN", "BETWEEN", "BY", "CASCADE", "CASE", "CAST",
    "CHECK", "COLLATE", "COLUMN", "COMMIT", "CONFLICT", "CONSTRAINT", "CREATE", "CROSS",
    "CURRENT", "CURRENT_DATE", "CURRENT_TIME", "CURRENT_TIMESTAMP", "DATABASE", "DEFAULT",
    "DEFERRABLE", "DEFERRED", "DELETE", "DESC", "DETACH", "DISTINCT", "DO", "DROP", "EACH",
    "ELSE", "END", "ESCAPE", "EXCEPT", "EXCLUDE", "EXCLUSIVE", "EXISTS", "EXPLAIN", "FAIL",
    "FILTER", "FIRST", "FOLLOWING", "FOR", "FOREIGN", "FROM", "FULL", "GENERATED", "GLOB",
    "GROUP", "GROUPS", "HAVING", "IF", "IGNORE", "IMMEDIATE", "IN", "INDEX", "INDEXED",
    "INITIALLY", "INNER", "INSERT", "INSTEAD", "INTERSECT", "INTO", "IS", "ISNULL", "JOIN",
    "KEY", "LAST", "LEFT", "LIKE", "LIMIT", "MATCH", "MATERIALIZED", "NATURAL", "NO", "NOT",
    "NOTHING", "NOTNULL", "NULL", "NULLS", "OF", "OFFSET", "ON", "OR", "ORDER", "OTHERS",
    "OUTER", "OVER", "PARTITION", "PLAN", "PRAGMA", "PRECEDING", "PRIMARY", "QUERY", "RAISE",
    "RANGE", "RECURSIVE", "REFERENCES", "REGEXP", "REINDEX", "RELEASE", "RENAME", "REPLACE",
    "RESTRICT", "RETURNING", "RIGHT", "ROLLBACK", "ROW", "ROWS", "SAVEPOINT", "SELECT", "SET",
    "STRICT", "TABLE", "TEMP", "TEMPORARY", "THEN", "TIES", "TO", "TRANSACTION", "TRIGGER",
    "UNBOUNDED", "UNION", "UNIQUE", "UPDATE", "USING", "VACUUM", "VALUES", "VIEW", "VIRTUAL",
    "WHEN", "WHERE", "WINDOW", "WITH", "WITHOUT",
)

SQLITE_FUNCTIONS: tuple[str, ...] = (
    "abs", "avg", "changes", "char", "coalesce", "count", "date", "datetime", "glob", "group_concat",
    "hex", "ifnull", "iif", "instr", "json", "json_array", "json_extract", "json_object",
    "julianday", "last_insert_rowid", "length", "like", "lower", "ltrim", "max", "min", "nullif",
    "printf", "quote", "random", "randomblob", "replace", "round", "rtrim", "sqlite_version",
    "strftime", "substr", "sum", "time", "total", "total_changes", "trim", "typeof", "unicode",
    "upper", "zeroblob",
)

COLUMN_TYPES: tuple[str, ...] = ("INTEGER", "TEXT", "REAL", "BLOB", "NUMERIC", "")


def quote_identifier(name: str) -> str:
    """Quote a table/column name for safe use in SQL; inner double quotes are doubled."""
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: Any) -> str:
    """Return ``value`` as a SQL literal, as used in SQL dumps."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex().upper() + "'"
    return "'" + str(value).replace("'", "''") + "'"


@dataclass(frozen=True)
class Statement:
    """One SQL statement found in a script, with its position in the original text."""

    text: str
    start: int
    end: int


def split_statements(script: str) -> list[Statement]:
    """Split a SQL script into complete statements.

    ``sqlite3.complete_statement`` understands strings, comments and
    ``CREATE TRIGGER ... BEGIN ... END`` blocks, so we cut the script at every
    semicolon where the text collected so far forms a complete statement.
    Trailing text without a semicolon is returned as a final statement.
    """
    statements: list[Statement] = []
    start = 0
    for match in re.finditer(";", script):
        end = match.end()
        chunk = script[start:end]
        if sqlite3.complete_statement(chunk):
            _append_statement(statements, script, start, end)
            start = end
    if script[start:].strip():
        _append_statement(statements, script, start, len(script))
    return statements


def _append_statement(result: list[Statement], script: str, start: int, end: int) -> None:
    """Add ``script[start:end]`` to ``result`` unless it only holds whitespace or comments."""
    chunk = script[start:end]
    stripped = chunk.strip()
    leading = len(chunk) - len(chunk.lstrip())
    if strip_comments(stripped).strip(" \t\r\n;"):
        result.append(Statement(stripped, start + leading, start + leading + len(stripped)))


def statement_at(script: str, position: int) -> Statement | None:
    """Return the statement that contains (or ends just before) ``position``."""
    statements = split_statements(script)
    for statement in statements:
        if statement.start <= position <= statement.end:
            return statement
    previous = [s for s in statements if s.end <= position]
    return previous[-1] if previous else (statements[0] if statements else None)


_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?(\*/|$)", re.DOTALL)


def strip_comments(sql: str) -> str:
    """Remove ``--`` and ``/* */`` comments (string literals are tokenized first to stay safe)."""
    parts: list[str] = []
    for token in tokenize(sql, keep_comments=True):
        if token.kind != "comment":
            parts.append(token.text)
    return "".join(parts)


@dataclass(frozen=True)
class Token:
    """A lexical token: kind is one of word, string, identifier, number, comment, space, symbol."""

    kind: str
    text: str
    start: int


_TOKEN_RE = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<comment>--[^\n]*|/\*.*?(?:\*/|$))
  | (?P<string>'(?:[^']|'')*'?)
  | (?P<identifier>"(?:[^"]|"")*"?|`(?:[^`]|``)*`?|\[[^\]]*\]?)
  | (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|0[xX][0-9a-fA-F]+)
  | (?P<word>[A-Za-z_\u0080-￿][A-Za-z0-9_$\u0080-￿]*)
  | (?P<symbol>\|\||<<|>>|<=|>=|==|!=|<>|.)
    """,
    re.VERBOSE | re.DOTALL,
)


def tokenize(sql: str, keep_comments: bool = False) -> list[Token]:
    """Split ``sql`` into tokens. Whitespace is always kept so the text can be rebuilt."""
    tokens: list[Token] = []
    for match in _TOKEN_RE.finditer(sql):
        kind = match.lastgroup or "symbol"
        if kind == "comment" and not keep_comments:
            continue
        tokens.append(Token(kind, match.group(), match.start()))
    return tokens


def unquote_identifier(text: str) -> str:
    """Remove SQL identifier quotes: ``"a""b"`` -> ``a"b``, ``[x]`` -> ``x``."""
    if len(text) >= 2:
        first, last = text[0], text[-1]
        if first == '"' and last == '"':
            return text[1:-1].replace('""', '"')
        if first == "`" and last == "`":
            return text[1:-1].replace("``", "`")
        if first == "[" and last == "]":
            return text[1:-1]
        if first == "'" and last == "'":
            return text[1:-1].replace("''", "'")
    return text


def first_keyword(sql: str) -> str:
    """Return the first keyword of a statement in upper case ('' if there is none)."""
    for token in tokenize(sql):
        if token.kind == "word":
            return token.text.upper()
        if token.kind != "space":
            return ""
    return ""
