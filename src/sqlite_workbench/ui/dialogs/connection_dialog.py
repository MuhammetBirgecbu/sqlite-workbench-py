"""Single-window database connection manager with Host / URL mode and Test Connection."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.drivers import DEFAULT_PORTS, ConnectParams, Driver, create_driver
from sqlite_workbench.utils.connections import ConnectionProfile, ConnectionStore
from sqlite_workbench.utils.i18n import label as ui_text
from sqlite_workbench.ui.worker import run_in_thread

_ICONS_DIR = Path(__file__).resolve().parents[2] / "resources" / "db_icons"
_ENGINES: tuple[tuple[str, str], ...] = (
    ("sqlite", "SQLite"),
    ("postgresql", "PostgreSQL"),
    ("mysql", "MySQL"),
    ("mariadb", "MariaDB"),
)
_SSL_MODES: tuple[str, ...] = ("disable", "prefer", "require", "verify-full")
# Administrator names the servers' own installers create; an empty name would mean the Windows user.
DEFAULT_USERS = {"postgresql": "postgres", "mysql": "root", "mariadb": "root"}


class ConnectionDialog(QDialog):
    """Connect to a local SQLite file or manage/open saved remote SQL connections."""

    def __init__(
        self,
        store: ConnectionStore,
        parent: QWidget | None = None,
        driver_factory: Callable[[str], Driver] = create_driver,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._driver_factory = driver_factory
        self._active_profile_id: str | None = None
        self._selected_kind: str = "postgresql"
        self.result_kind: str | None = None
        self.selected_profile: ConnectionProfile | None = None
        self.connect_params: ConnectParams | None = None

        self.setWindowTitle(ui_text("Connect to Database"))
        self.resize(820, 490)
        self._build_ui()
        self._reload_profiles()
        self._select_engine("postgresql", reset_port=True)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setSpacing(12)

        # Left pane: saved connections
        left = QVBoxLayout()
        left.addWidget(QLabel(ui_text("Saved connections")))
        self.profile_list = QListWidget()
        self.profile_list.setMinimumWidth(220)
        self.profile_list.currentItemChanged.connect(self._on_profile_selected)
        left.addWidget(self.profile_list)

        left_btns = QHBoxLayout()
        self.new_button = QPushButton(ui_text("New"))
        self.new_button.clicked.connect(self._new_profile)
        self.delete_button = QPushButton(ui_text("Delete"))
        self.delete_button.clicked.connect(self._delete_profile)
        left_btns.addWidget(self.new_button)
        left_btns.addWidget(self.delete_button)
        left.addLayout(left_btns)
        root.addLayout(left, 1)

        # Right pane: engine cards + Host/URL form + actions
        right = QVBoxLayout()
        right.setSpacing(10)

        cards_row = QHBoxLayout()
        self.engine_group = QButtonGroup(self)
        self.engine_group.setExclusive(True)
        self.engine_buttons: dict[str, QToolButton] = {}
        for kind, title in _ENGINES:
            btn = QToolButton()
            btn.setText(title)
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(32, 32))
            btn.setMinimumSize(110, 66)
            icon_path = _ICONS_DIR / f"{kind}.svg"
            if icon_path.exists():
                btn.setIcon(QIcon(str(icon_path)))
            btn.clicked.connect(lambda _c=False, k=kind: self._select_engine(k, reset_port=True))
            self.engine_group.addButton(btn)
            self.engine_buttons[kind] = btn
            cards_row.addWidget(btn)
        right.addLayout(cards_row)

        # SQLite info pane vs remote connection form
        self.mode_stack = QStackedWidget()
        sqlite_page = QWidget()
        sq_layout = QVBoxLayout(sqlite_page)
        sq_layout.addStretch()
        sq_hint = QLabel(ui_text("Click Connect to choose a local SQLite database file."))
        sq_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sq_hint.setWordWrap(True)
        sq_layout.addWidget(sq_hint)
        sq_layout.addStretch()
        self.mode_stack.addWidget(sqlite_page)

        remote_page = QWidget()
        remote_layout = QVBoxLayout(remote_page)
        remote_layout.setContentsMargins(0, 0, 0, 0)

        by_row = QHBoxLayout()
        by_row.addWidget(QLabel(ui_text("Connect by:")))
        self.host_radio = QRadioButton(ui_text("Host"))
        self.url_radio = QRadioButton(ui_text("URL"))
        self.host_radio.setChecked(True)
        self.host_radio.toggled.connect(self._on_connect_by_toggled)
        by_row.addWidget(self.host_radio)
        by_row.addWidget(self.url_radio)
        by_row.addStretch()
        remote_layout.addLayout(by_row)

        name_form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("My Database")
        name_form.addRow(ui_text("Name:"), self.name_edit)
        remote_layout.addLayout(name_form)

        self.input_stack = QStackedWidget()

        # Host fields
        host_widget = QWidget()
        host_form = QFormLayout(host_widget)
        host_form.setContentsMargins(0, 0, 0, 0)

        host_port_row = QHBoxLayout()
        self.host_edit = QLineEdit("localhost")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(5432)
        self.port_spin.setMinimumWidth(85)
        host_port_row.addWidget(self.host_edit, 1)
        host_port_row.addWidget(QLabel(ui_text("Port:")))
        host_port_row.addWidget(self.port_spin)
        host_form.addRow(ui_text("Host:"), host_port_row)

        self.database_edit = QLineEdit()
        host_form.addRow(ui_text("Database:"), self.database_edit)

        self.user_edit = QLineEdit()
        host_form.addRow(ui_text("Username:"), self.user_edit)

        pw_row = QHBoxLayout()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.save_password_check = QCheckBox(ui_text("Save password"))
        self.save_password_check.setChecked(True)
        pw_row.addWidget(self.password_edit, 1)
        pw_row.addWidget(self.save_password_check)
        host_form.addRow(ui_text("Password:"), pw_row)

        ssl_schema_row = QHBoxLayout()
        self.ssl_combo = QComboBox()
        self.ssl_combo.addItems(list(_SSL_MODES))
        self.ssl_combo.setCurrentText("prefer")
        self.schema_label = QLabel(ui_text("Schema:"))
        self.schema_edit = QLineEdit("public")
        ssl_schema_row.addWidget(self.ssl_combo)
        ssl_schema_row.addSpacing(12)
        ssl_schema_row.addWidget(self.schema_label)
        ssl_schema_row.addWidget(self.schema_edit, 1)
        host_form.addRow("SSL:", ssl_schema_row)
        self.input_stack.addWidget(host_widget)

        # URL field
        url_widget = QWidget()
        url_form = QFormLayout(url_widget)
        url_form.setContentsMargins(0, 0, 0, 0)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("postgresql://user:password@localhost:5432/database")
        url_form.addRow("URL:", self.url_edit)
        self.url_save_pw_hint = QLabel(ui_text("Switch to Host to adjust individual fields or save options."))
        url_form.addRow("", self.url_save_pw_hint)
        self.input_stack.addWidget(url_widget)

        remote_layout.addWidget(self.input_stack)

        self.read_only_check = QCheckBox(ui_text("Connect read-only"))
        self.read_only_check.setChecked(True)
        remote_layout.addWidget(self.read_only_check)
        remote_layout.addStretch()

        self.mode_stack.addWidget(remote_page)
        right.addWidget(self.mode_stack, 1)

        # Test status line
        test_row = QHBoxLayout()
        self.test_button = QPushButton(ui_text("Test Connection"))
        self.test_button.clicked.connect(self.test_connection_async)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.status_label, 1)
        right.addLayout(test_row)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.cancel_button = QPushButton(ui_text("Cancel"))
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton(ui_text("Save"))
        self.save_button.clicked.connect(self.save_current_profile)
        self.connect_button = QPushButton(ui_text("Connect"))
        self.connect_button.setDefault(True)
        self.connect_button.clicked.connect(self._on_connect_clicked)
        btn_row.addWidget(self.cancel_button)
        btn_row.addWidget(self.save_button)
        btn_row.addWidget(self.connect_button)
        right.addLayout(btn_row)

        root.addLayout(right, 3)

    # ------------------------------------------------------------ profiles
    def _reload_profiles(self, select_id: str | None = None) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for profile in self.store.list():
            tag = {"postgresql": "PG", "mysql": "MySQL", "mariadb": "MariaDB"}.get(profile.kind, profile.kind)
            item = QListWidgetItem(f"{profile.name} ({tag})")
            item.setData(Qt.ItemDataRole.UserRole, profile.id)
            self.profile_list.addItem(item)
            if select_id and profile.id == select_id:
                self.profile_list.setCurrentItem(item)
        self.profile_list.blockSignals(False)
        self.delete_button.setEnabled(self.profile_list.currentItem() is not None)

    def _on_profile_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        self.delete_button.setEnabled(current is not None)
        if current is None:
            return
        profile_id = current.data(Qt.ItemDataRole.UserRole)
        profile = self.store.get(profile_id)
        if profile is None:
            return
        self._active_profile_id = profile.id
        self.host_radio.setChecked(True)
        self._select_engine(profile.kind, reset_port=False)
        self.name_edit.setText(profile.name)
        self.host_edit.setText(profile.host)
        self.port_spin.setValue(profile.port)
        self.database_edit.setText(profile.database)
        self.user_edit.setText(profile.user)
        self.ssl_combo.setCurrentText(profile.ssl_mode)
        self.schema_edit.setText(profile.schema or "public")
        self.read_only_check.setChecked(profile.read_only)
        self.save_password_check.setChecked(profile.save_password)
        saved_pw = self.store.get_password(profile.id) if profile.save_password else ""
        self.password_edit.setText(saved_pw or "")
        self.status_label.setText("")

    def _new_profile(self) -> None:
        self._active_profile_id = None
        self.profile_list.clearSelection()
        self.profile_list.setCurrentRow(-1)
        self.delete_button.setEnabled(False)
        self.name_edit.clear()
        self.host_edit.setText("localhost")
        self.port_spin.setValue(DEFAULT_PORTS.get(self._selected_kind, 5432))
        self.database_edit.clear()
        self.user_edit.setText(DEFAULT_USERS.get(self._selected_kind, ""))
        self.password_edit.clear()
        self.url_edit.clear()
        self.ssl_combo.setCurrentText("prefer")
        self.schema_edit.setText("public")
        self.read_only_check.setChecked(True)
        self.save_password_check.setChecked(True)
        self.status_label.setText("")
        if self._selected_kind == "sqlite":
            self._select_engine("postgresql", reset_port=True)

    def _delete_profile(self) -> None:
        item = self.profile_list.currentItem()
        if item is None:
            return
        profile_id = item.data(Qt.ItemDataRole.UserRole)
        self.store.delete(profile_id)
        self._active_profile_id = None
        self._reload_profiles()

    # ------------------------------------------------------------ engines
    def _select_engine(self, kind: str, reset_port: bool = True) -> None:
        self._selected_kind = kind
        if kind in self.engine_buttons:
            self.engine_buttons[kind].setChecked(True)
        is_sqlite = kind == "sqlite"
        self.mode_stack.setCurrentIndex(0 if is_sqlite else 1)
        self.test_button.setEnabled(not is_sqlite)
        self.save_button.setEnabled(not is_sqlite)
        if not is_sqlite:
            is_pg = kind == "postgresql"
            self.schema_label.setVisible(is_pg)
            self.schema_edit.setVisible(is_pg)
            if reset_port:
                self.port_spin.setValue(DEFAULT_PORTS.get(kind, 5432))
                if self.user_edit.text() in ("", *DEFAULT_USERS.values()):
                    self.user_edit.setText(DEFAULT_USERS.get(kind, ""))
        self.status_label.setText("")

    def _on_connect_by_toggled(self, host_checked: bool) -> None:
        if host_checked:
            raw_url = self.url_edit.text().strip()
            if raw_url:
                try:
                    parsed = ConnectParams.from_dsn(raw_url, read_only=self.read_only_check.isChecked())
                except ValueError:
                    pass
                else:
                    self._apply_params_to_form(parsed)
            self.input_stack.setCurrentIndex(0)
        else:
            self.input_stack.setCurrentIndex(1)

    def _apply_params_to_form(self, params: ConnectParams) -> None:
        self._select_engine(params.kind, reset_port=False)
        self.host_edit.setText(params.host)
        self.port_spin.setValue(params.port)
        self.database_edit.setText(params.database)
        self.user_edit.setText(params.user)
        self.password_edit.setText(params.password)
        self.ssl_combo.setCurrentText(params.ssl_mode)
        if params.schema:
            self.schema_edit.setText(params.schema)

    # ------------------------------------------------------------ actions
    def build_params_and_profile(self) -> tuple[ConnectionProfile, ConnectParams]:
        """Validate form inputs and return ``(profile, connect_params)``."""
        if self.url_radio.isChecked():
            raw_url = self.url_edit.text().strip()
            if not raw_url:
                raise ValueError(ui_text("Enter a connection URL."))
            params = ConnectParams.from_dsn(raw_url, read_only=self.read_only_check.isChecked())
            self._selected_kind = params.kind
        else:
            host = self.host_edit.text().strip()
            if not host:
                raise ValueError(ui_text("Host is required."))
            params = ConnectParams(
                kind=self._selected_kind,
                host=host,
                port=self.port_spin.value(),
                database=self.database_edit.text().strip(),
                user=self.user_edit.text().strip(),
                password=self.password_edit.text(),
                ssl_mode=self.ssl_combo.currentText(),
                read_only=self.read_only_check.isChecked(),
                schema=(self.schema_edit.text().strip() or "public") if self._selected_kind == "postgresql" else None,
            )

        name = self.name_edit.text().strip() or params.display_name
        profile = ConnectionProfile(
            name=name,
            kind=params.kind,
            host=params.host,
            port=params.port,
            database=params.database,
            user=params.user,
            ssl_mode=params.ssl_mode,
            read_only=params.read_only,
            schema=params.schema,
            save_password=self.save_password_check.isChecked(),
        )
        if self._active_profile_id:
            profile.id = self._active_profile_id
        return profile, params

    def save_current_profile(self) -> ConnectionProfile | None:
        if self._selected_kind == "sqlite":
            return None
        try:
            profile, params = self.build_params_and_profile()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return None
        pw_ok = self.store.save(profile, password=params.password if profile.save_password else None)
        self._active_profile_id = profile.id
        self._reload_profiles(select_id=profile.id)
        if not pw_ok:
            QMessageBox.information(
                self,
                ui_text("Save password"),
                ui_text("No system credential vault is available. The password was not saved."),
            )
        return profile

    def test_connection(self) -> bool:
        if self._selected_kind == "sqlite":
            return False
        try:
            _profile, params = self.build_params_and_profile()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return False

        drv = self._driver_factory(params.kind)
        try:
            drv.connect(params)
            version = drv.server_version()
            self.status_label.setText(f"{ui_text('Connection succeeded')}: {version}")
            return True
        except Exception as exc:
            self.status_label.setText(f"{ui_text('Connection failed')}: {exc}")
            return False
        finally:
            try:
                drv.close()
            except Exception:
                pass

    def test_connection_async(self) -> None:
        """Run ``Test Connection`` on a background thread so timeouts never freeze the dialog."""
        if self._selected_kind == "sqlite":
            return
        try:
            _profile, params = self.build_params_and_profile()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return

        self.test_button.setEnabled(False)
        self.status_label.setText(ui_text("Testing connection…"))

        def _probe() -> str:
            drv = self._driver_factory(params.kind)
            try:
                drv.connect(params)
                return drv.server_version()
            finally:
                try:
                    drv.close()
                except Exception:
                    pass

        def _ok(version: str) -> None:
            self.test_button.setEnabled(self._selected_kind != "sqlite")
            self.status_label.setText(f"{ui_text('Connection succeeded')}: {version}")

        def _fail(msg: str) -> None:
            self.test_button.setEnabled(self._selected_kind != "sqlite")
            self.status_label.setText(f"{ui_text('Connection failed')}: {msg}")

        run_in_thread(self, _probe, on_done=_ok, on_error=_fail)

    def _on_connect_clicked(self) -> None:
        if self._selected_kind == "sqlite":
            self.result_kind = "sqlite"
            self.selected_profile = None
            self.connect_params = None
            self.accept()
            return
        try:
            profile, params = self.build_params_and_profile()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return
        self.result_kind = params.kind
        self.selected_profile = profile
        self.connect_params = params
        self.accept()
