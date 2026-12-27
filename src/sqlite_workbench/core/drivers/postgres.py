"""PostgreSQL driver backed by ``psycopg`` (v3)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlite_workbench.core.connection import CursorLike
from sqlite_workbench.core.dialects import POSTGRES_DIALECT
from sqlite_workbench.core.drivers.base import ConnectParams, Driver
from sqlite_workbench.core.schema import Column, ForeignKey, Schema, SchemaObject

_FK_ACTIONS: dict[str, str] = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}


def _use_raw_text(conn: Any) -> None:
    """Exchange text with a ``SQL_ASCII`` database as UTF-8, decoded on our side.

    Such a database stores whatever bytes it was given and psycopg returns them
    as ``bytes``, table names included. Asking the server for UTF-8 instead makes
    it reject a whole query because of one old Windows-1254 value, so bytes that
    are not UTF-8 are shown as ``\\xNN``.
    """
    from psycopg import Cursor
    from psycopg.adapt import Loader

    def decode(data: Any) -> str:
        return bytes(data).decode("utf-8", "backslashreplace")

    class RawTextLoader(Loader):
        def load(self, data: Any) -> str:
            return decode(data)

    class RawTextCursor(Cursor):
        def execute(self, query: Any, params: Any = None, **options: Any) -> Any:
            return super().execute(query.encode() if isinstance(query, str) else query, params, **options)

        @property
        def description(self) -> list[tuple] | None:
            result = self.pgresult
            if result is None or not result.nfields:
                return None
            return [(decode(result.fname(i) or b""), result.ftype(i), None, None, None, None, None)
                    for i in range(result.nfields)]

    conn.execute("SET client_encoding TO SQL_ASCII")
    for type_name in ("text", "varchar", "bpchar", "name"):
        conn.adapters.register_loader(type_name, RawTextLoader)
    conn.adapters.register_loader(0, RawTextLoader)  # types psycopg does not know
    conn.cursor_factory = RawTextCursor


class PostgresDriver(Driver):
    """Driver for PostgreSQL servers using ``psycopg`` in autocommit mode."""

    dialect = POSTGRES_DIALECT
    supports_schemas = True
    ddl_auto_commits = False

    def __init__(self) -> None:
        self._conn: Any = None
        self._params: ConnectParams | None = None
        self._schema: str = "public"

    @property
    def is_open(self) -> bool:
        return self._conn is not None and not self._conn.closed

    def connect(self, params: ConnectParams) -> None:
        import psycopg

        self.close()
        conn = psycopg.connect(
            host=params.host,
            port=params.port,
            dbname=params.database,
            user=params.user,
            password=params.password,
            sslmode=params.ssl_mode,
            connect_timeout=params.connect_timeout,
            application_name="SQLite Workbench",
            autocommit=True,
        )
        try:
            if conn.info.parameter_status("server_encoding") == "SQL_ASCII":
                _use_raw_text(conn)
            schema = params.schema or "public"
            conn.execute(f"SET search_path TO {self.dialect.quote_identifier(schema)}")
            if params.statement_timeout_ms > 0:
                conn.execute(f"SET statement_timeout = {int(params.statement_timeout_ms)}")
            if params.read_only:
                conn.execute("SET default_transaction_read_only = on")
        except Exception:
            conn.close()
            raise
        self._conn = conn
        self._params = params
        self._schema = schema

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> CursorLike:
        cur = self._conn.cursor()
        if params:
            cur.execute(sql, params)
        else:
            # Passing no params avoids psycopg scanning user SQL for literal '%' characters.
            cur.execute(sql)
        return cur

    def cancel(self) -> None:
        conn = self._conn
        if conn is None or conn.closed:
            return
        if hasattr(conn, "cancel_safe"):
            conn.cancel_safe()
        else:
            conn.cancel()

    def server_version(self) -> str:
        row = self.execute("SHOW server_version").fetchone()
        ver = row[0] if row else ""
        return f"PostgreSQL {ver}".strip()

    def list_schemas(self) -> list[str]:
        rows = self.execute(
            "SELECT nspname FROM pg_catalog.pg_namespace "
            "WHERE nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp%' "
            "ORDER BY CASE WHEN nspname = 'public' THEN 0 ELSE 1 END, lower(nspname)"
        ).fetchall()
        return [r[0] for r in rows]

    def set_schema(self, schema: str) -> None:
        self.execute(f"SET search_path TO {self.dialect.quote_identifier(schema)}")
        self._schema = schema

    def estimate_row_count(self, table: str, schema: str | None = None) -> int | None:
        target = schema or self._schema or "public"
        row = self.execute(
            "SELECT c.reltuples::bigint "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s",
            (target, table),
        ).fetchone()
        if not row or row[0] is None or int(row[0]) < 0:
            return None
        return int(row[0])

    def load_schema(self, schema: str | None = None) -> Schema:
        target = schema or self._schema or "public"
        result = Schema()

        # 1. Tables and views in target schema
        rel_rows = self.execute(
            "SELECT c.oid, c.relname, c.relkind, "
            "CASE WHEN c.relkind = 'v' THEN pg_catalog.pg_get_viewdef(c.oid, true) END "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm') "
            "ORDER BY lower(c.relname)",
            (target,),
        ).fetchall()
        if not rel_rows:
            return result

        # 2. Primary key attribute positions per relation oid
        pk_rows = self.execute(
            "SELECT con.conrelid, con.conkey "
            "FROM pg_catalog.pg_constraint con "
            "JOIN pg_catalog.pg_namespace n ON n.oid = con.connamespace "
            "WHERE n.nspname = %s AND con.contype = 'p'",
            (target,),
        ).fetchall()
        pk_positions: dict[int, dict[int, int]] = {
            oid: {attnum: pos for pos, attnum in enumerate(conkey or (), start=1)}
            for oid, conkey in pk_rows
        }

        # 3. Columns of all tables and views in target schema
        col_rows = self.execute(
            "SELECT a.attrelid, a.attnum, a.attname, "
            "pg_catalog.format_type(a.atttypid, a.atttypmod), "
            "a.attnotnull, pg_catalog.pg_get_expr(d.adbin, d.adrelid), a.attgenerated "
            "FROM pg_catalog.pg_attribute a "
            "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm') "
            "AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY a.attrelid, a.attnum",
            (target,),
        ).fetchall()

        cols_by_oid: dict[int, list[Column]] = defaultdict(list)
        attname_by_oid: dict[tuple[int, int], str] = {}
        for relid, attnum, attname, col_type, not_null, default, generated in col_rows:
            attname_by_oid[(relid, attnum)] = attname
            pk_pos = pk_positions.get(relid, {}).get(attnum, 0)
            hidden = 2 if generated else 0
            cid = len(cols_by_oid[relid])
            cols_by_oid[relid].append(
                Column(
                    cid=cid,
                    name=attname,
                    type=col_type or "",
                    not_null=bool(not_null),
                    default=default,
                    pk=pk_pos,
                    hidden=hidden,
                )
            )

        # 4. Foreign keys (handles composite keys without information_schema Cartesian bugs)
        fk_rows = self.execute(
            "SELECT con.conrelid, con.confrelid, ref_c.relname, "
            "con.conkey, con.confkey, con.confupdtype, con.confdeltype "
            "FROM pg_catalog.pg_constraint con "
            "JOIN pg_catalog.pg_class c ON c.oid = con.conrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_catalog.pg_class ref_c ON ref_c.oid = con.confrelid "
            "WHERE n.nspname = %s AND con.contype = 'f' "
            "ORDER BY con.oid",
            (target,),
        ).fetchall()
        # Fetch referenced column names even if parent lives in another schema
        missing_parent_oids = {
            confrelid
            for _, confrelid, _, _, confkey, _, _ in fk_rows
            for att in (confkey or ())
            if (confrelid, att) not in attname_by_oid
        }
        if missing_parent_oids:
            extra = self.execute(
                "SELECT attrelid, attnum, attname FROM pg_catalog.pg_attribute "
                "WHERE attrelid = ANY(%s) AND attnum > 0 AND NOT attisdropped",
                (list(missing_parent_oids),),
            ).fetchall()
            for relid, attnum, attname in extra:
                attname_by_oid[(relid, attnum)] = attname

        fks_by_oid: dict[int, list[ForeignKey]] = defaultdict(list)
        for conrelid, confrelid, ref_name, conkey, confkey, upd, delete in fk_rows:
            from_cols = [attname_by_oid.get((conrelid, a), "") for a in (conkey or ())]
            to_cols = [attname_by_oid.get((confrelid, a), "") for a in (confkey or ())]
            upd_key = upd.decode() if isinstance(upd, bytes) else str(upd)
            del_key = delete.decode() if isinstance(delete, bytes) else str(delete)
            fks_by_oid[conrelid].append(
                ForeignKey(
                    table=ref_name,
                    from_columns=from_cols,
                    to_columns=to_cols,
                    on_update=_FK_ACTIONS.get(upd_key, "NO ACTION"),
                    on_delete=_FK_ACTIONS.get(del_key, "NO ACTION"),
                )
            )

        for oid, relname, relkind, view_def in rel_rows:
            is_view = relkind in ("v", "m")
            obj_type = "view" if is_view else "table"
            sql = f"CREATE VIEW {self.dialect.quote_identifier(relname)} AS\n{view_def}" if view_def else None
            obj = SchemaObject(
                type=obj_type,
                name=relname,
                tbl_name=relname,
                sql=sql,
                columns=cols_by_oid.get(oid, []),
                foreign_keys=[] if is_view else fks_by_oid.get(oid, []),
            )
            (result.views if is_view else result.tables).append(obj)

        # 5. Indexes and triggers
        idx_rows = self.execute(
            "SELECT i.relname, t.relname, pg_catalog.pg_get_indexdef(ix.indexrelid), ix.indkey, ix.indrelid "
            "FROM pg_catalog.pg_index ix "
            "JOIN pg_catalog.pg_class i ON i.oid = ix.indexrelid "
            "JOIN pg_catalog.pg_class t ON t.oid = ix.indrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = %s AND NOT ix.indisprimary "
            "ORDER BY lower(i.relname)",
            (target,),
        ).fetchall()
        for idx_name, tbl_name, idx_sql, indkey, indrelid in idx_rows:
            attnums = [int(x) for x in str(indkey).split()] if not isinstance(indkey, Sequence) else list(indkey)
            idx_cols = [
                Column(
                    cid=pos,
                    name=attname_by_oid.get((indrelid, att), "<expr>") if att else "<expr>",
                    type="",
                    not_null=False,
                    default=None,
                    pk=0,
                )
                for pos, att in enumerate(attnums)
            ]
            result.indexes.append(SchemaObject("index", idx_name, tbl_name, idx_sql, idx_cols))

        trg_rows = self.execute(
            "SELECT tg.tgname, c.relname, pg_catalog.pg_get_triggerdef(tg.oid, true) "
            "FROM pg_catalog.pg_trigger tg "
            "JOIN pg_catalog.pg_class c ON c.oid = tg.tgrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND NOT tg.tgisinternal "
            "ORDER BY lower(tg.tgname)",
            (target,),
        ).fetchall()
        for trg_name, tbl_name, trg_sql in trg_rows:
            result.triggers.append(SchemaObject("trigger", trg_name, tbl_name, trg_sql))

        return result
