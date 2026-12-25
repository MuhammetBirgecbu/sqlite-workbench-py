"""MySQL and MariaDB driver backed by ``PyMySQL``."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import ssl
from typing import Any

from sqlite_workbench.core.connection import CursorLike
from sqlite_workbench.core.dialects import MYSQL_DIALECT
from sqlite_workbench.core.drivers.base import ConnectParams, Driver
from sqlite_workbench.core.schema import Column, ForeignKey, Schema, SchemaObject


def _build_ssl_context(mode: str) -> ssl.SSLContext | None:
    mode = mode.lower()
    if mode == "disable":
        return None
    if mode == "verify-full":
        return ssl.create_default_context()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class MySqlDriver(Driver):
    """Driver for MySQL and MariaDB servers using ``PyMySQL`` in autocommit mode."""

    dialect = MYSQL_DIALECT
    supports_schemas = False
    ddl_auto_commits = True

    def __init__(self) -> None:
        self._conn: Any = None
        self._params: ConnectParams | None = None
        self._thread_id: int | None = None
        self._version_text: str = ""

    @property
    def is_open(self) -> bool:
        return self._conn is not None and bool(getattr(self._conn, "open", False))

    def _open_raw(self, params: ConnectParams, ssl_ctx: ssl.SSLContext | None) -> Any:
        import pymysql

        kwargs: dict[str, Any] = {
            "host": params.host,
            "port": params.port,
            "user": params.user,
            "password": params.password,
            "database": params.database,
            "charset": "utf8mb4",
            "connect_timeout": params.connect_timeout,
            "autocommit": True,
        }
        if ssl_ctx is not None:
            kwargs["ssl"] = ssl_ctx
        return pymysql.connect(**kwargs)

    def connect(self, params: ConnectParams) -> None:
        import pymysql

        self.close()
        ssl_mode = params.ssl_mode.lower()
        if ssl_mode == "prefer":
            try:
                conn = self._open_raw(params, _build_ssl_context("require"))
            except pymysql.Error:
                conn = self._open_raw(params, None)
        else:
            conn = self._open_raw(params, _build_ssl_context(ssl_mode))

        try:
            cur = conn.cursor()
            cur.execute("SELECT VERSION()")
            row = cur.fetchone()
            ver = str(row[0]) if row else ""
            if params.statement_timeout_ms > 0:
                if "mariadb" in ver.lower():
                    secs = max(0.001, params.statement_timeout_ms / 1000.0)
                    cur.execute(f"SET SESSION max_statement_time = {secs:.3f}")
                else:
                    cur.execute(f"SET SESSION max_execution_time = {int(params.statement_timeout_ms)}")
            if params.read_only:
                cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.close()
        except Exception:
            conn.close()
            raise

        self._conn = conn
        self._params = params
        self._thread_id = conn.thread_id()
        self._version_text = ver

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None
                self._thread_id = None

    def begin(self, read_only: bool = False) -> None:
        self.execute("START TRANSACTION READ ONLY" if read_only else "START TRANSACTION")

    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> CursorLike:
        cur = self._conn.cursor()
        if params:
            cur.execute(sql, params)
        else:
            # Passing None/omitting args avoids PyMySQL formatting literal '%' in user SQL.
            cur.execute(sql)
        return cur

    def cancel(self) -> None:
        if self._params is None or self._thread_id is None or not self.is_open:
            return
        try:
            ssl_ctx = None if self._params.ssl_mode.lower() == "disable" else _build_ssl_context(self._params.ssl_mode)
            killer = self._open_raw(self._params, ssl_ctx)
            try:
                with killer.cursor() as cur:
                    cur.execute(f"KILL QUERY {int(self._thread_id)}")
            finally:
                killer.close()
        except Exception:
            pass

    def server_version(self) -> str:
        ver = self._version_text
        if not ver and self.is_open:
            row = self.execute("SELECT VERSION()").fetchone()
            ver = str(row[0]) if row else ""
        engine = "MariaDB" if "mariadb" in ver.lower() else "MySQL"
        return f"{engine} {ver}".strip()

    def estimate_row_count(self, table: str, schema: str | None = None) -> int | None:
        row = self.execute(
            "SELECT TABLE_ROWS FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            (table,),
        ).fetchone()
        if not row or row[0] is None:
            return None
        return int(row[0])

    def load_schema(self, schema: str | None = None) -> Schema:
        result = Schema()
        db_row = self.execute("SELECT DATABASE()").fetchone()
        db_name = schema or (db_row[0] if db_row else None)
        if not db_name:
            return result

        # 1. Tables and views
        tbl_rows = self.execute(
            "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = %s ORDER BY LOWER(TABLE_NAME)",
            (db_name,),
        ).fetchall()
        if not tbl_rows:
            return result

        view_defs: dict[str, str] = {}
        for v_name, v_def in self.execute(
            "SELECT TABLE_NAME, VIEW_DEFINITION FROM information_schema.VIEWS WHERE TABLE_SCHEMA = %s",
            (db_name,),
        ).fetchall():
            if v_def:
                view_defs[v_name] = f"CREATE VIEW {self.dialect.quote_identifier(v_name)} AS\n{v_def}"

        # 2. Primary keys
        pk_positions: dict[str, dict[str, int]] = defaultdict(dict)
        for tbl_name, col_name, pos in self.execute(
            "SELECT TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION "
            "FROM information_schema.KEY_COLUMN_USAGE "
            "WHERE TABLE_SCHEMA = %s AND CONSTRAINT_NAME = 'PRIMARY' "
            "ORDER BY TABLE_NAME, ORDINAL_POSITION",
            (db_name,),
        ).fetchall():
            pk_positions[tbl_name][col_name] = int(pos)

        # 3. Columns
        cols_by_table: dict[str, list[Column]] = defaultdict(list)
        for tbl_name, col_name, col_type, is_nullable, default, extra in self.execute(
            "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s "
            "ORDER BY TABLE_NAME, ORDINAL_POSITION",
            (db_name,),
        ).fetchall():
            cid = len(cols_by_table[tbl_name])
            hidden = 2 if "GENERATED" in str(extra or "").upper() else 0
            cols_by_table[tbl_name].append(
                Column(
                    cid=cid,
                    name=col_name,
                    type=col_type or "",
                    not_null=str(is_nullable).upper() == "NO",
                    default=None if default is None else str(default),
                    pk=pk_positions.get(tbl_name, {}).get(col_name, 0),
                    hidden=hidden,
                )
            )

        # 4. Foreign keys
        fk_groups: dict[tuple[str, str], ForeignKey] = {}
        for tbl_name, con_name, col_name, ref_tbl, ref_col, upd_rule, del_rule in self.execute(
            "SELECT k.TABLE_NAME, k.CONSTRAINT_NAME, k.COLUMN_NAME, "
            "k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, "
            "r.UPDATE_RULE, r.DELETE_RULE "
            "FROM information_schema.KEY_COLUMN_USAGE k "
            "JOIN information_schema.REFERENTIAL_CONSTRAINTS r "
            "ON r.CONSTRAINT_SCHEMA = k.TABLE_SCHEMA "
            "AND r.TABLE_NAME = k.TABLE_NAME "
            "AND r.CONSTRAINT_NAME = k.CONSTRAINT_NAME "
            "WHERE k.TABLE_SCHEMA = %s AND k.REFERENCED_TABLE_NAME IS NOT NULL "
            "ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION",
            (db_name,),
        ).fetchall():
            fk = fk_groups.setdefault(
                (tbl_name, con_name),
                ForeignKey(ref_tbl, [], [], str(upd_rule or "NO ACTION"), str(del_rule or "NO ACTION")),
            )
            fk.from_columns.append(col_name)
            fk.to_columns.append(ref_col or "")

        fks_by_table: dict[str, list[ForeignKey]] = defaultdict(list)
        for (tbl_name, _con_name), fk in fk_groups.items():
            fks_by_table[tbl_name].append(fk)

        for tbl_name, tbl_type in tbl_rows:
            is_view = "VIEW" in str(tbl_type).upper()
            obj = SchemaObject(
                type="view" if is_view else "table",
                name=tbl_name,
                tbl_name=tbl_name,
                sql=view_defs.get(tbl_name) if is_view else None,
                columns=cols_by_table.get(tbl_name, []),
                foreign_keys=[] if is_view else fks_by_table.get(tbl_name, []),
            )
            (result.views if is_view else result.tables).append(obj)

        # 5. Indexes and triggers
        idx_cols_map: dict[tuple[str, str], list[Column]] = defaultdict(list)
        for tbl_name, idx_name, col_name in self.execute(
            "SELECT TABLE_NAME, INDEX_NAME, COLUMN_NAME "
            "FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = %s AND INDEX_NAME <> 'PRIMARY' "
            "ORDER BY LOWER(INDEX_NAME), SEQ_IN_INDEX",
            (db_name,),
        ).fetchall():
            cols = idx_cols_map[(tbl_name, idx_name)]
            cols.append(Column(len(cols), col_name or "<expr>", "", False, None, 0))
        for (tbl_name, idx_name), cols in idx_cols_map.items():
            result.indexes.append(SchemaObject("index", idx_name, tbl_name, None, cols))

        for trg_name, tbl_name, stmt in self.execute(
            "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_STATEMENT "
            "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = %s "
            "ORDER BY LOWER(TRIGGER_NAME)",
            (db_name,),
        ).fetchall():
            result.triggers.append(SchemaObject("trigger", trg_name, tbl_name, stmt))

        return result
