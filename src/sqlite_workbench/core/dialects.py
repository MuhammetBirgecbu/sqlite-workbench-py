"""SQL dialect helpers for SQLite, PostgreSQL, and MySQL / MariaDB."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dialect:
    """Describes the SQL syntax differences of a database engine."""

    name: str
    placeholder: str
    quote_char: str = '"'
    cast_text_type: str = "TEXT"
    contains_template: str = "instr(lower(CAST({col} AS {text_type})), lower({p})) > 0"
    like_escape_char: str = "\\"

    def quote_identifier(self, name: str) -> str:
        """Quote a table, schema, or column identifier safely."""
        q = self.quote_char
        return q + name.replace(q, q + q) + q

    def qualified(self, schema: str | None, name: str) -> str:
        """Quote ``name``, optionally prefixed with ``schema``."""
        if schema:
            return f"{self.quote_identifier(schema)}.{self.quote_identifier(name)}"
        return self.quote_identifier(name)

    def contains_expr(self, column_sql: str) -> str:
        """Case-insensitive substring search predicate for one column."""
        return self.contains_template.format(
            col=column_sql,
            text_type=self.cast_text_type,
            p=self.placeholder,
        )

    def contains_param(self, text: str) -> str:
        """Value for the placeholder of :meth:`contains_expr`."""
        return f"%{self.escape_like(text)}%" if " LIKE " in self.contains_template else text

    def like_expr(self, column_sql: str) -> str:
        """``LIKE`` predicate with an explicit ``ESCAPE`` character."""
        return f"{column_sql} LIKE {self.placeholder} ESCAPE '{self.like_escape_char}'"

    def escape_like(self, text: str) -> str:
        """Escape ``LIKE`` wildcards (``%``, ``_``) and the escape character itself."""
        esc = self.like_escape_char
        return text.replace(esc, esc + esc).replace("%", esc + "%").replace("_", esc + "_")

    def limit_offset(self) -> str:
        """Parameterized ``LIMIT ... OFFSET ...`` clause."""
        return f"LIMIT {self.placeholder} OFFSET {self.placeholder}"


SQLITE_DIALECT = Dialect(
    name="sqlite",
    placeholder="?",
    quote_char='"',
    cast_text_type="TEXT",
    # Same matches as instr(lower(...), lower(...)) in less than half the time
    contains_template="CAST({col} AS {text_type}) LIKE {p} ESCAPE '\\'",
    like_escape_char="\\",
)

POSTGRES_DIALECT = Dialect(
    name="postgresql",
    placeholder="%s",
    quote_char='"',
    cast_text_type="TEXT",
    contains_template="strpos(lower(CAST({col} AS {text_type})), lower({p})) > 0",
    like_escape_char="\\",
)

MYSQL_DIALECT = Dialect(
    name="mysql",
    placeholder="%s",
    quote_char="`",
    cast_text_type="CHAR",
    contains_template="LOCATE(lower({p}), lower(CAST({col} AS {text_type}))) > 0",
    like_escape_char="|",
)

DIALECTS: dict[str, Dialect] = {
    "sqlite": SQLITE_DIALECT,
    "postgresql": POSTGRES_DIALECT,
    "mysql": MYSQL_DIALECT,
    "mariadb": MYSQL_DIALECT,
}
