# Geliştirme Planı: Uzak Veritabanı Bağlantıları (PostgreSQL + MySQL/MariaDB)

> Hedef sürüm: **0.4.0** · Durum: **Uygulandı** (belge sürümü: v2) · Repo: `sqlite-workbench-py`

## 1. Amaç
SQLite Workbench'i, SQLite dosyalarının yanında **PostgreSQL** ve **MySQL / MariaDB** sunucularına da bağlanabilen bir istemciye genişletmek. Uzak bağlantılarda ilk sürümün odağı: **bağlan → şemayı gör → verilere göz at → SQL çalıştır → CSV/JSON dışa aktar.**

### Alınan kararlar (önceki konuşmadan)
| Karar | Değer |
|---|---|
| Desteklenen motorlar | SQLite (mevcut), PostgreSQL, MySQL, MariaDB |
| Sürücüler | `psycopg[binary]` (PG), `PyMySQL` (MySQL + MariaDB ortak) |
| Sürücü dağıtımı | Opsiyonel değil, **EXE'ye gömülü** (~5–10 MB artış) |
| Şifre saklama | `keyring` (Windows Credential Manager / macOS Keychain / Secret Service) |
| UI donmaması | Bağlantı, şema yükleme ve SQL çalıştırma **arka plan thread**'inde |
| Uzak DB'de kapalı özellikler | Edit Pragmas, Tablo tasarımı (ALTER/rebuild), VACUUM/Compact, SQL dump import/export, yedekleme |

### Kapsam dışı (bu sürümde yok)
- NoSQL (MongoDB, Redis…), Oracle, SQL Server, Db2 vb.
- **SSH tüneli** (ileride eklenebilir, bkz. §12)
- Uzak tablolarda hücre düzenleme / yeni kayıt formu (Browse Data salt okunur)
- PostgreSQL'de `$$ ... $$` fonksiyon gövdeleri ve MySQL `DELIMITER` komutu ile tam uyumlu script bölme (bilinen sınırlama olarak belgelenir)

---

## 2. Mevcut Durum Analizi
Kod tabanı katmanlı (`core` → `models` → `ui`) ama **`core` katmanı SQLite'a sıkı bağlı**:

| Dosya | SQLite'a bağımlılık | Uzak DB'de ne olacak |
|---|---|---|
| `core/database.py` | `sqlite3`, transaction/PRAGMA mantığı (31 referans) | Aynen kalır; yanına `RemoteDatabase` gelir |
| `core/schema.py` | `sqlite_master`, `PRAGMA table_xinfo / foreign_key_list` | Motor başına `load_schema()` (information_schema) |
| `core/pragmas.py`, `core/tools.py` | Tamamen SQLite | Uzak bağlantıda gizlenir |
| `core/table_builder.py` | ALTER/rebuild SQLite prosedürü | Uzak bağlantıda gizlenir |
| `core/filters.py` | `?` placeholder, `LIKE ... ESCAPE '\'` | Dialect üzerinden üretilecek |
| `core/exporters.py` | `quote_identifier`, `SELECT *` | CSV/JSON dialect ile çalışır; SQL dump kapalı |
| `core/sqlutils.py` | `sqlite3.complete_statement` ile bölme | Çoğu PG/MySQL scripti için yeterli; sınırlama belgelenir |
| `models/table_model.py` | `_rowid_`, `?`, `instr()`, `LIMIT ? OFFSET ?` | Dialect + salt okunur mod |
| `models/formatting.py` | Sadece `None/bytes/int/float/str` | `Decimal`, `datetime`, `UUID`, `dict/list` (JSON), `memoryview` eklenecek |
| `ui/context.py` | `self.db = Database()` sabit | Aktif bağlantıyı tutan ortak arayüz |
| `ui/main_window.py` | `_update_state()` sadece `read_only`'ye bakıyor, `PRAGMA encoding` okuyor | **Capabilities** bayraklarına göre açma/kapama |
| `utils/project.py` | `.swproj` sadece dosya yolu tutuyor | v2: bağlantı profili referansı |

**Sonuç:** Mevcut `Database` sınıfını yeniden yazmak yerine, UI'ın kullandığı **ortak yüzeyi** bir protokole çıkarıp uzak motorlar için ikinci bir uygulama yazmak en az riskli yol. 138 mevcut test korunur.

---

## 3. Hedef Mimari

```mermaid
flowchart TD
    UI["UI: MainWindow, Tabs, Docks"] --> CTX["AppContext"]
    CTX -->|"aktif bağlantı"| PROTO["DatabaseLike protokolü"]
    PROTO --> SQLITE["Database (SQLite, mevcut)"]
    PROTO --> REMOTE["RemoteDatabase"]
    REMOTE --> WORKER["DbWorker (QThread)"]
    WORKER --> DRV_PG["PostgresDriver (psycopg)"]
    WORKER --> DRV_MY["MySqlDriver (PyMySQL)"]
    SQLITE --> DIA_S["SqliteDialect"]
    DRV_PG --> DIA_P["PostgresDialect"]
    DRV_MY --> DIA_M["MySqlDialect"]
    CTX --> CAPS["Capabilities bayrakları"]
    CAPS --> UI
    PROFILES["ConnectionProfile + keyring"] --> REMOTE
```

### 3.1 Üç temel kavram
1. **Dialect** — SQL metni üretimindeki farklar (saf Python, bağlantı gerektirmez, kolay test edilir).
2. **Driver** — Bağlanma, sorgu çalıştırma, şema okuma, iptal (DB-API sarmalayıcı).
3. **Capabilities** — Bağlantının neleri desteklediği; UI sadece buna bakar, motor adına bakmaz.

### 3.2 Dialect arayüzü (`core/dialects.py`)
```python
@dataclass(frozen=True)
class Dialect:
    name: str                      # "sqlite" | "postgresql" | "mysql"
    placeholder: str               # "?" | "%s"
    def quote_identifier(self, name: str) -> str: ...
    def qualified(self, schema: str | None, name: str) -> str: ...
    def contains_expr(self, column_sql: str) -> str: ...   # büyük/küçük harf duyarsız "içerir"
    def like_escape_clause(self) -> str: ...
    def limit_offset(self) -> str: ...                      # "LIMIT {p} OFFSET {p}"
    def escape_percent(self, sql: str) -> str: ...          # PG/MySQL'de parametreli sorguda "%" -> "%%"
```

| Fark | SQLite | PostgreSQL | MySQL / MariaDB |
|---|---|---|---|
| Tanımlayıcı tırnağı | `"x"` | `"x"` | `` `x` `` |
| Placeholder | `?` | `%s` | `%s` |
| Metne çevirme | `CAST(x AS TEXT)` | `CAST(x AS TEXT)` | `CAST(x AS CHAR)` |
| "İçerir" araması | `instr(lower(..), lower(?)) > 0` | `strpos(lower(..), lower(%s)) > 0` | `LOCATE(lower(%s), lower(..)) > 0` |
| LIKE escape | `ESCAPE '\'` | `ESCAPE '\'` | `ESCAPE '|'` (MySQL'de `\` string içinde kaçış karakteri) |
| Literal `%` (parametreli sorgu) | sorun yok | `%%` gerekir | `%%` gerekir |

> [!WARNING]
> `core/filters.py` ve `TableModel._where()` şu an `?` ve `instr()` metnini doğrudan üretiyor. Bunların **dialect parametresi alacak şekilde** değiştirilmesi gerekiyor. Varsayılan `SqliteDialect` verilerek mevcut çağrılar ve testler bozulmadan geçiş yapılır.

### 3.3 Ortak yüzey: `DatabaseLike` protokolü (`core/connection.py`)
UI'ın bugün `ctx.db` üzerinden kullandığı üyeler çıkarılıp `typing.Protocol` yapılır:

```python
class DatabaseLike(Protocol):
    dialect: Dialect
    capabilities: Capabilities
    read_only: bool
    @property
    def is_open(self) -> bool: ...
    @property
    def has_unsaved_changes(self) -> bool: ...
    @property
    def display_name(self) -> str: ...          # "shop.db" veya "postgres@db.local:5432/shop"
    def execute(self, sql: str, params=(), source: str = "app") -> CursorLike: ...
    def query(self, sql: str, params=()) -> list[tuple]: ...
    def query_value(self, sql: str, params=()) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...
    def add_log_listener(self, listener) -> None: ...
    def add_change_listener(self, listener) -> None: ...
    def load_schema(self) -> Schema: ...         # motor başına farklı
```

- Mevcut `Database` sınıfına sadece `dialect`, `capabilities`, `display_name`, `load_schema()` eklenir (mevcut davranış değişmez).
- `RemoteDatabase` aynı protokolü uygular; içeride bir `Driver` ve `DbWorker` kullanır.

### 3.4 Capabilities (`core/connection.py`)
```python
@dataclass(frozen=True)
class Capabilities:
    edit_rows: bool          # Browse Data'da hücre düzenleme / yeni kayıt / silme
    alter_table: bool        # Tablo oluştur/düzenle, indeks oluştur
    pragmas: bool            # Edit Pragmas sekmesi
    maintenance: bool        # VACUUM, integrity/quick/fk check, optimize
    sql_dump: bool           # SQL dosyası import/export
    csv_import: bool
    backup: bool             # "Veritabanını yedekle"
    schemas: bool            # PG şema (namespace) seçici
    transactions: bool       # Kaydet / Geri al butonları

SQLITE_CAPS   = Capabilities(True, True, True, True, True, True, True, False, True)
REMOTE_CAPS   = Capabilities(False, False, False, False, False, False, False, ..., True)
```
`MainWindow._update_state()` içindeki `writable` mantığı bu bayraklara göre yeniden yazılır; sekmeler (`PragmasTab`) `setTabVisible()` ile gizlenir.

---

## 4. Sürücü Katmanı (`core/drivers/`)

```
core/drivers/
├── __init__.py        # DRIVERS kayıt tablosu + get_driver(kind) ile lazy import
├── base.py            # Driver soyut sınıfı, ConnectParams, DriverError
├── postgres.py
└── mysql.py
```

> [!TIP]
> **Lazy import kuralı (lokal SQLite açılış hızını korumak için):**
> `psycopg`, `pymysql` (ve dolaylı olarak `cryptography`) modülleri dosya üst seviyesinde **import edilmez**; yalnızca `get_driver(kind)` veya `connect()` çağrıldığında yüklenir. Aynı şekilde `connection_dialog.py` da mevcut `Diagram` diyaloğunda olduğu gibi sadece *"Veritabanına bağlan"* açıldığında import edilir. Böylece lokal SQLite kullanımında açılış süresi ve RAM tüketimi etkilenmez.

### 4.1 `base.py`
```python
@dataclass
class ConnectParams:
    kind: str            # "postgresql" | "mysql" | "mariadb"
    host: str
    port: int
    database: str
    user: str
    password: str
    ssl_mode: str = "prefer"      # disable | prefer | require | verify-full
    connect_timeout: int = 10
    statement_timeout_ms: int = 0  # 0 = sınırsız
    read_only: bool = False
    schema: str | None = None      # sadece PG

class Driver(ABC):
    dialect: Dialect
    def connect(self, params: ConnectParams) -> None: ...
    def close(self) -> None: ...
    def execute(self, sql: str, params=()) -> RemoteCursor: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def cancel(self) -> None: ...                 # başka thread'den güvenle çağrılabilir
    def server_version(self) -> str: ...
    def list_schemas(self) -> list[str]: ...
    def load_schema(self, schema: str | None) -> Schema: ...
```

### 4.2 PostgreSQL (`postgres.py`)
- Bağlantı: `psycopg.connect(host=…, port=…, dbname=…, user=…, password=…, sslmode=…, connect_timeout=…, application_name="SQLite Workbench")`.
- `autocommit=False` (Kaydet / Geri al ile uyumlu). Salt okunur profilde: `SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY`.
- `statement_timeout` > 0 ise `SET statement_timeout = …`.
- **Hata sonrası:** PG'de bir sorgu hata verince transaction `aborted` olur → `RemoteDatabase` hatayı yakalayınca **otomatik `ROLLBACK TO SAVEPOINT`** (her kullanıcı komutundan önce `SAVEPOINT sw_stmt`) ile önceki başarılı değişiklikleri korur.
- İptal: `conn.cancel_safe()` (psycopg ≥ 3.2) / `conn.cancel()`.
- Şema okuma:
  - Tablolar/view'lar: `information_schema.tables` (`table_schema = %s`)
  - Sütunlar: `information_schema.columns` (`ordinal_position`, `data_type`, `is_nullable`, `column_default`)
  - PK: `information_schema.table_constraints` + `key_column_usage`
  - FK: `information_schema.referential_constraints` + `key_column_usage` (ER diyagramı için)
  - İndeksler: `pg_indexes`; Trigger'lar: `information_schema.triggers`
- Sonuç mevcut `Schema` / `SchemaObject` / `Column` / `ForeignKey` dataclass'larına çevrilir → şema ağacı, otomatik tamamlama ve ER diyagramı **değişmeden** çalışır.

### 4.3 MySQL / MariaDB (`mysql.py`)
- Bağlantı: `pymysql.connect(host, port, user, password, database, charset="utf8mb4", connect_timeout, ssl=…, autocommit=False)`.
- `PyMySQL[rsa]` kullanılır → MySQL 8'in varsayılan `caching_sha2_password` kimlik doğrulaması için `cryptography` gerekir.
- Salt okunur profil: `SET SESSION TRANSACTION READ ONLY`.
- Zaman aşımı: MySQL `SET SESSION max_execution_time = …` (sadece SELECT), MariaDB `SET SESSION max_statement_time = …` (saniye) → `server_version()` içindeki `MariaDB` ifadesine göre seçilir.
- İptal: ikinci kısa ömürlü bağlantıdan `KILL QUERY <connection_id>`.
- Şema okuma: `information_schema.tables / columns / key_column_usage / statistics / triggers` (`table_schema = DATABASE()`).

> [!IMPORTANT]
> **MySQL'de DDL otomatik commit yapar.** `CREATE/ALTER/DROP` çalıştırıldığında bekleyen tüm değişiklikler kalıcı olur ve Geri al işe yaramaz. SQL sekmesinde DDL algılanıp bekleyen değişiklik varsa kullanıcıya **onay sorusu** gösterilmeli.

### 4.4 Değer tipleri (`models/formatting.py`)
Uzak sürücüler SQLite'ta olmayan Python tipleri döndürür:

| Tip | Görüntü | CSV/JSON export |
|---|---|---|
| `decimal.Decimal` | `str(value)`, sağa hizalı | JSON'da string (hassasiyet kaybı olmasın) |
| `datetime / date / time` | ISO 8601 | ISO 8601 string |
| `uuid.UUID` | `str` | `str` |
| `dict / list` (PG `json/jsonb`) | `json.dumps(…, ensure_ascii=False)` | JSON'da yerel nesne |
| `memoryview` (PG `bytea`) | `bytes`'a çevrilip BLOB gibi | base64 |
| `bool` | `true/false` | `true/false` |
| `timedelta` (PG `interval`) | `str` | `str` |

---

## 5. Arka Plan Çalıştırma (`core/worker.py` + `ui/`)

DB-API bağlantıları **thread-safe değildir** → her uzak bağlantı için **tek bir worker thread** bağlantının sahibi olur; tüm sorgular sırayla bu thread'de çalışır.

```mermaid
sequenceDiagram
    participant UI as UI (ana thread)
    participant RDB as RemoteDatabase
    participant W as DbWorker (QThread)
    participant S as Sunucu
    UI->>RDB: run_async(sql)
    RDB->>W: istek kuyruğa (signal)
    UI-->>UI: İlerleme göstergesi + Durdur butonu
    W->>S: execute(sql)
    S-->>W: satırlar (fetchmany, en fazla 10.000)
    W-->>RDB: sonuç (signal)
    RDB-->>UI: StatementResult
    UI->>RDB: cancel() [Durdur]
    RDB->>S: cancel / KILL QUERY (ayrı yol)
```

### Hangi işlemler asenkron?
| İşlem | 1. aşama | Not |
|---|---|---|
| Bağlan / Bağlantıyı Test Et | **Asenkron** | Zaman aşımı 10 sn |
| Şema yükleme | **Asenkron** | Şema ağacında "Yükleniyor…" |
| SQL sekmesi çalıştırma | **Asenkron** + Durdur | Mevcut `QProgressDialog` yerine worker sinyalleri |
| Browse Data ilk yükleme | **Asenkron** | `count(*)` + ilk sayfa |
| Browse Data `fetchMore()` | Senkron (worker'a bloklayan çağrı) | Qt `fetchMore` senkron tasarlandığı için; uzakta `CHUNK_SIZE = 200` ve `statement_timeout` ile sınırlanır |
| CSV/JSON export | **Asenkron** + ilerleme | Satır satır akış (mevcut streaming yapısı) |

> [!NOTE]
> SQLite yolu **değişmez** (yerel ve hızlı olduğu için senkron kalır). `AppContext` asenkron API'yi sadece `RemoteDatabase` için kullanır; böylece mevcut 138 test etkilenmez.

### Büyük tablolarda `count(*)`
PostgreSQL'de milyonlarca satırlık tabloda `SELECT count(*)` saniyeler sürebilir. Filtre yokken:
- PG: `SELECT reltuples::bigint FROM pg_class WHERE oid = %s::regclass` ile **tahmini** sayı, başlıkta `~1.2M satır` gösterimi.
- MySQL: `information_schema.tables.table_rows` (InnoDB'de tahmini).
- Filtre varsa gerçek `count(*)` (zaman aşımına tabi).

---

## 6. Bağlantı Profilleri ve Güvenlik (`utils/connections.py`)

```python
@dataclass
class ConnectionProfile:
    id: str                 # uuid4
    name: str               # "Üretim - Sipariş DB"
    kind: str               # postgresql | mysql | mariadb
    host: str
    port: int               # 5432 / 3306 varsayılan
    database: str
    user: str
    ssl_mode: str = "prefer"
    read_only: bool = True  # GÜVENLİ VARSAYILAN
    schema: str | None = None
    save_password: bool = True
    color: str | None = None   # ör. üretim bağlantısını kırmızı göstermek
```

- Profiller **şifresiz** olarak `QSettings` içinde JSON listesi şeklinde saklanır (`connections/profiles`).
- Şifre: `keyring.set_password("SQLiteWorkbench", profile.id, password)`. (`keyring` yalnızca şifre okuma/kaydetme/silme sırasında lazy import edilir.)
- `keyring` backend'i yoksa (ör. bazı Linux ortamları) → **şifre asla düz metin yazılmaz**, her bağlantıda sorulur ve kullanıcıya bilgi verilir.
- Profil silinince `keyring.delete_password(...)` da çağrılır.
- SQL Günlüğü ve hata mesajlarında şifre/DSN **asla loglanmaz** (`ConnectParams.__repr__` şifreyi maskeler).
- `.swproj` dosyasına sadece `profile.id` + görünen ad yazılır; şifre ve host bilgisi paylaşılan proje dosyasına girmez.

### Proje dosyası v2 (`utils/project.py`)
```json
{
  "version": 2,
  "database": null,
  "connection": {"profile_id": "3f6c…", "name": "Sipariş DB", "kind": "postgresql"},
  "read_only": true,
  "browse_table": "public.orders",
  "current_tab": 3,
  "sql_tabs": [{"title": "SQL 1", "text": "SELECT 1;", "path": null}]
}
```
v1 dosyaları aynen okunmaya devam eder. Profil bu bilgisayarda yoksa: "Bu proje `Sipariş DB` bağlantısını kullanıyor, bağlantıyı oluşturmak ister misiniz?" sorusu.

---

## 7. Arayüz Değişiklikleri

### 7.1 Yeni: Bağlantı penceresi (`ui/dialogs/connection_dialog.py`)
```
┌ Veritabanına bağlan ───────────────────────────────────────────┐
│ Kayıtlı bağlantılar │ Tür:  [SQLite] [PostgreSQL] [MySQL] [MariaDB] │
│ ───────────────────│ Ad:        [Sipariş DB              ]     │
│ ● Sipariş DB (PG)   │ Sunucu:    [db.local      ] Port: [5432]   │
│ ● Blog (MySQL)      │ Veritabanı:[shop                    ]     │
│                     │ Kullanıcı: [app_user                ]     │
│ [+ Yeni] [Sil]      │ Şifre:     [••••••••] [x] Şifreyi kaydet  │
│                     │ SSL:       [prefer ▾]                     │
│                     │ [x] Salt okunur bağlan  Şema: [public ▾]  │
│                     │ [Bağlantıyı test et]  ✓ PostgreSQL 16.4   │
│                     │                [İptal]  [Kaydet]  [Bağlan]│
└────────────────────────────────────────────────────────────────┘
```
- Tür kartları: DBeaver benzeri ikon + ad (ikonlar `resources/` altında SVG).
- **SQLite** kartı seçilince form yerine mevcut "Dosya seç" akışı açılır (tek giriş noktası).
- Tür değişince port varsayılanı otomatik gelir (5432 / 3306).
- "Bağlantıyı test et" asenkron; başarıda sunucu sürümü, hatada okunabilir mesaj (yanlış şifre, host bulunamadı, SSL hatası, zaman aşımı).

### 7.2 Menü ve araç çubuğu
- **Dosya → Veritabanına bağlan…** (`Ctrl+Shift+N`)
- **Dosya → Son bağlantılar** alt menüsü (son dosyalar listesinin yanında)
- Araç çubuğunda "Aç" butonunun yanına **"Bağlan"** butonu

### 7.3 Mevcut ekranlara etkiler
| Ekran | Uzak bağlantıda davranış |
|---|---|
| Veritabanı yapısı | Şema ağacı çalışır; "Tablo oluştur/düzenle/sil", "İndeks oluştur" gizli. PG'de üstte **şema seçici** |
| Verilere göz at | Salt okunur (`editable=False`), filtre/arama/sıralama çalışır; Yeni/Çoğalt/Sil butonları gizli |
| Veritabanı ayarları (Pragmas) | Sekme gizlenir; yerine ileride "Sunucu bilgisi" gelebilir |
| SQL çalıştır | Çalışır (asenkron + Durdur). Otomatik tamamlama uzak şemadan beslenir. MySQL'de DDL uyarısı |
| Kaydet / Geri al | `commit()` / `rollback()` ile çalışır (salt okunur profilde zaten pasif) |
| ER diyagramı | FK bilgisi information_schema'dan geldiği için çalışır |
| Grafik (Plot) | Çalışır |
| Hücre düzenle dock | Salt görüntüleme |
| Dışa aktar | CSV, JSON açık; SQL dump kapalı |
| İçe aktar | Kapalı (1. sürüm) |
| Araçlar menüsü | VACUUM / integrity / optimize gizli |
| Durum çubuğu | `PostgreSQL 16 · app_user@db.local:5432/shop · Salt okunur` + profil rengi |
| Pencere başlığı | `SQLite Workbench - Sipariş DB (PostgreSQL)` |

### 7.4 i18n
`utils/i18n.py` `TR` sözlüğüne yaklaşık 40–50 yeni anahtar (bağlantı penceresi, hata mesajları, durum çubuğu, uyarılar). Mevcut canlı dil değiştirme mekanizmasına (`_capture_labels` / `_retranslate`) yeni pencere de bağlanır.

---

## 8. Dosya Değişiklik Özeti

### Yeni dosyalar
| Dosya | İçerik |
|---|---|
| `core/dialects.py` | `Dialect` + `SQLITE`, `POSTGRES`, `MYSQL` örnekleri |
| `core/connection.py` | `DatabaseLike` protokolü, `Capabilities`, `CursorLike` |
| `core/remote.py` | `RemoteDatabase` (protokol uygulaması, transaction + savepoint mantığı) |
| `core/drivers/__init__.py`, `base.py`, `postgres.py`, `mysql.py` | Sürücüler |
| `core/worker.py` | `DbWorker` (QObject + QThread), istek/sonuç sinyalleri, iptal |
| `utils/connections.py` | `ConnectionProfile`, profil deposu, keyring yardımcıları |
| `ui/dialogs/connection_dialog.py` | Bağlantı penceresi |
| `resources/db_icons/*.svg` | Motor ikonları |
| `docker/compose.test.yml` | Yerel test için PG 16 / MySQL 8.4 / MariaDB 11 |
| `tests/test_dialects.py`, `test_connections.py`, `test_remote_fake.py`, `test_remote_pg.py`, `test_remote_mysql.py`, `test_connection_dialog.py` | Testler |

### Değişecek dosyalar
| Dosya | Değişiklik |
|---|---|
| `core/database.py` | `dialect`, `capabilities`, `display_name`, `load_schema()` eklenir |
| `core/filters.py` | `build_where(filters, dialect=SQLITE)` |
| `core/exporters.py` | `quote_identifier` → `db.dialect.quote_identifier`; JSON `default=` yeni tipler |
| `core/executor.py` | Uzak sonuçlar için `rowcount`, `description` farkları; asenkron çağrı yolu |
| `models/table_model.py` | Dialect kullanımı, uzakta salt okunur + `CHUNK_SIZE`, tahmini sayım |
| `models/formatting.py` | Yeni değer tipleri |
| `ui/context.py` | `self.db: DatabaseLike`, `connect_remote(profile)`, asenkron şema yükleme |
| `ui/main_window.py` | Menü/araç çubuğu, capability tabanlı `_update_state()`, `PRAGMA encoding` sadece SQLite'ta |
| `ui/tabs/*.py`, `ui/docks/*.py` | Capability'ye göre buton gizleme; SQL sekmesi asenkron çalıştırma |
| `utils/project.py` | Proje v2 |
| `utils/i18n.py` | Yeni çeviriler |
| `pyproject.toml` | Bağımlılıklar, `remote` pytest marker'ı, sürüm `0.4.0` |
| `scripts/build_exe.py` | PyInstaller toplama ayarları |
| `.github/workflows/tests.yml` | PG/MySQL/MariaDB servisleriyle entegrasyon job'u |
| `README.md` | "Uzak veritabanları" bölümü, sınırlamalar |

---

## 9. Paketleme

### `pyproject.toml`
```toml
dependencies = [
    "PySide6>=6.6",
    "matplotlib>=3.8",
    "psycopg[binary]>=3.2",
    "PyMySQL[rsa]>=1.1",
    "keyring>=25",
]

[tool.pytest.ini_options]
markers = ["remote: gerçek PostgreSQL/MySQL sunucusu gerektirir"]
```

### `scripts/build_exe.py` ek argümanları
```python
"--collect-binaries", "psycopg_binary",   # libpq ve bağımlı DLL'ler
"--hidden-import", "psycopg_binary",
"--collect-submodules", "keyring.backends",
"--hidden-import", "win32ctypes.core",    # Windows Credential Manager backend
```
- Beklenen boyut artışı: `psycopg-binary` ~4–6 MB, `cryptography` ~3–4 MB, `PyMySQL` + `keyring` < 1 MB.
- `test_packaging.py`'ye: build argümanlarında bu girdilerin bulunduğunu doğrulayan test.
- Yeni EXE'de manuel kontrol: PG ve MySQL'e bağlanma, şifre kaydetme/okuma (Credential Manager).

> [!IMPORTANT]
> **PyInstaller paketleme testi atlanmamalı:** `psycopg`, `pymysql`, `cryptography` ve `keyring` lazy import edildiği için PyInstaller'ın statik analizi bu modülleri kaçırabilir ve eksik paket/DLL hatası uygulama açılırken değil, **kullanıcı ilk kez bağlanmaya çalıştığında** ortaya çıkar. Yeni bir sürücü eklendiğinde `--hidden-import` / `--collect-binaries` listesi güncellenmeli ve `test_packaging.py` + EXE smoke testi mutlaka çalıştırılmalıdır.

---

## 10. Test Stratejisi

### 10.1 Birim testleri (her zaman çalışır, sunucu gerektirmez)
- `test_dialects.py`: tırnaklama (``a`b`` → ``` `a``b` ```), placeholder, `contains_expr`, LIKE escape, `%` kaçışı.
- `test_filters.py` (genişletme): aynı filtrenin üç dialect için doğru SQL + parametre üretmesi.
- `test_connections.py`: profil kaydet/yükle/sil; `keyring` **sahte backend** (`keyring.backends.null` / bellek içi) ile; şifrenin `QSettings` dosyasında **bulunmadığının** doğrulanması.
- `test_remote_fake.py`: Sahte `Driver` ile `RemoteDatabase` transaction/savepoint akışı, hata sonrası kurtarma, capabilities.
- `test_formatting.py`: `Decimal`, `datetime`, `UUID`, `dict`, `memoryview` görüntü ve export.
- `test_connection_dialog.py`: Tür değişince port, test butonunun sahte driver ile sonuç göstermesi, şifrenin loga düşmemesi.
- `test_project.py` (genişletme): v1 okuma geriye uyumluluk, v2 yazma/okuma.

### 10.2 Entegrasyon testleri (`@pytest.mark.remote`)
Ortam değişkeni yoksa otomatik **skip**:
```
SW_TEST_PG_DSN=postgresql://test:test@localhost:5432/test
SW_TEST_MYSQL_DSN=mysql://test:test@localhost:3306/test
SW_TEST_MARIADB_DSN=mysql://test:test@localhost:3307/test
```
Senaryolar: bağlan → kitapçı örnek şemasını oluştur → şema okuma (tablo, sütun, PK, FK, view, index) → Browse Data filtre/arama/sıralama/sayfalama → SQL çalıştır (SELECT, INSERT + Geri al, hata sonrası kurtarma) → iptal → CSV/JSON export → salt okunur profilde yazma girişiminin reddedilmesi.

### 10.3 Yerel çalıştırma
```powershell
docker compose -f docker/compose.test.yml up -d
$env:SW_TEST_PG_DSN="postgresql://test:test@localhost:5432/test"
$env:SW_TEST_MYSQL_DSN="mysql://test:test@localhost:3306/test"
$env:SW_TEST_MARIADB_DSN="mysql://test:test@localhost:3307/test"
python -m pytest -q
```

### 10.4 CI (`.github/workflows/tests.yml`)
Mevcut `test` job'u aynen kalır (Windows + Linux, remote testler skip). Yeni **`remote-test`** job'u sadece `ubuntu-latest` üzerinde `services:` ile `postgres:16`, `mysql:8.4`, `mariadb:11` konteynerlerini ayağa kaldırıp `pytest -m remote` çalıştırır.

---

## 11. Uygulama Sırası (PR'lara bölünmüş)

Her adım kendi başına merge edilebilir ve testleri yeşil bırakır.

```mermaid
flowchart LR
    P1["PR1: Dialect + protokol"] --> P2["PR2: Sürücüler + RemoteDatabase"]
    P2 --> P3["PR3: Profiller + keyring + bağlantı penceresi"]
    P3 --> P4["PR4: UI entegrasyonu + capabilities"]
    P4 --> P5["PR5: Arka plan worker + iptal"]
    P5 --> P6["PR6: Paketleme + CI + README"]
```

| # | PR | İçerik | Kabul kriteri | Tahmini efor |
|---|---|---|---|---|
| 1 | **Dialect ve ortak protokol** | `dialects.py`, `connection.py`, `filters.py` / `table_model.py` / `exporters.py` dialect'e geçiş, `Database`'e `dialect`/`capabilities` | Davranış değişikliği yok, 138 test + yeni dialect testleri geçer | 1–2 gün |
| 2 | **Sürücüler ve RemoteDatabase** | `drivers/*`, `remote.py`, `formatting.py` yeni tipler, docker compose, remote testler | Kod üzerinden PG/MySQL/MariaDB'ye bağlanıp şema okunur, sorgu çalışır | 3–4 gün |
| 3 | **Bağlantı profilleri ve pencere** | `connections.py`, keyring, `connection_dialog.py`, ikonlar, i18n | Profil kaydet/sil, şifre Credential Manager'da, test butonu çalışır | 2–3 gün |
| 4 | **UI entegrasyonu** | `AppContext`, `MainWindow` capability'leri, sekme/buton gizleme, durum çubuğu, proje v2 | Uzak DB'de şema ağacı, Browse (salt okunur), SQL, export, ER diyagramı uçtan uca çalışır | 3–4 gün |
| 5 | **Arka plan worker** | `worker.py`, asenkron bağlan/şema/SQL/export, Durdur, tahmini sayım | Uzun sorguda UI donmaz, Durdur sorguyu sunucuda iptal eder | 2–3 gün |
| 6 | **Paketleme, CI, dokümantasyon** | `pyproject.toml`, `build_exe.py`, CI remote job, README | EXE'den PG/MySQL bağlantısı çalışır, CI yeşil | 1–2 gün |

**Toplam:** yaklaşık **12–18 iş günü** (tek geliştirici).

> [!TIP]
> PR1 tek başına bile değerli: SQL üretimini dialect'e taşıdığı için kod daha temiz olur ve sonraki adımların riskini büyük ölçüde düşürür. İlk iş olarak bununla başlamak önerilir.

---

## 12. Riskler ve Önlemler

| Risk | Etki | Önlem |
|---|---|---|
| Qt `fetchMore()` senkron → yavaş ağda kaydırma takılması | Orta | Uzakta `CHUNK_SIZE=200`, `statement_timeout`, ileride asenkron prefetch |
| PG transaction hata sonrası `aborted` durumu | Yüksek | Her kullanıcı komutu öncesi `SAVEPOINT`, hatada `ROLLBACK TO SAVEPOINT` |
| MySQL DDL'in örtük commit yapması | Orta | DDL algılanınca bekleyen değişiklik varsa onay sorusu |
| Script bölmede `$$` / `DELIMITER` | Düşük | 1. sürümde belgelenmiş sınırlama; "Seçimi çalıştır" ile tek blok çalıştırılabilir |
| `keyring` backend'i olmayan Linux | Düşük | Şifreyi her seferinde sor, düz metin yazma |
| `psycopg_binary` DLL'lerinin PyInstaller'a girmemesi | Orta | `--collect-binaries`, paketleme testi, EXE'de manuel smoke test |
| Üretim DB'sinde yanlışlıkla yazma | Yüksek | Profillerde **varsayılan salt okunur**, profil rengi, durum çubuğunda belirgin uyarı |
| Büyük tablolarda `count(*)` yavaşlığı | Orta | Filtresizken tahmini satır sayısı |
| Şifrenin log / hata mesajına sızması | Yüksek | `ConnectParams.__repr__` maskeleme, SQL log'a bağlantı bilgisi yazılmaması, test ile doğrulama |
| Uzak sürücülerin uygulama açılışını yavaşlatması | Düşük | `psycopg`, `pymysql`, `cryptography` ve `keyring` için lazy import; `connection_dialog` sadece açılırken yüklenir |

---

## 13. Açık Sorular

> [!IMPORTANT]
> Kodlamaya başlamadan önce netleştirilmesi gerekenler:
> 1. **Uzak DB'de yazma:** SQL sekmesinden `INSERT/UPDATE/DELETE` + Kaydet/Geri al akışı 1. sürümde açık olsun mu, yoksa ilk sürüm **tamamen salt okunur** mu? (Plan: açık, ama profil varsayılanı salt okunur.)
> 2. **PostgreSQL şema seçimi:** Sadece tek şema (varsayılan `public`) mı gösterilsin, yoksa şema ağacında tüm şemalar ayrı düğüm olarak mı?
> 3. **SSH tüneli** (sunucuya bastion üzerinden bağlanma) ileride gerekli mi? Gerekirse `sshtunnel`/`paramiko` ile ayrı bir PR olarak planlanır.
> 4. **Uygulama adı:** Artık sadece SQLite değil — `SQLite Workbench` adı korunacak mı?

---

## 14. Bitti Tanımı (Definition of Done)
- [x] PostgreSQL, MySQL ve MariaDB'ye bağlantı penceresinden bağlanılabiliyor, şifre güvenli saklanıyor.
- [x] Şema ağacı, Browse Data (salt okunur), SQL çalıştır, CSV/JSON export ve ER diyagramı uzak bağlantıda çalışıyor.
- [x] SQLite'a özel ekranlar uzak bağlantıda görünmüyor.
- [x] Uzun sorgular arayüzü dondurmuyor ve Durdur ile iptal edilebiliyor.
- [x] Mevcut 138 test + yeni birim testleri Windows/Linux CI'da, remote testler Linux CI'da yeşil.
- [ ] Windows EXE'den PG ve MySQL bağlantısı manuel olarak doğrulandı.
- [ ] README'de kurulum, kullanım ve bilinen sınırlamalar belgelendi; TR/EN çeviriler tamam.

## 15. Bilinen sınırlamalar
- MySQL `DELIMITER` komutu desteklenmez; o bir istemci komutudur. `CREATE TRIGGER / PROCEDURE ... BEGIN ... END` gövdeleri ve PostgreSQL `$$ ... $$` gövdeleri doğrudan çalıştırılabilir.
- `SELECT fonksiyon()` çağrısının veri değiştirip değiştirmediği SQL metninden anlaşılamaz. Böyle bir çağrı bekleyen işlem yokken hemen kalıcı olur.
- Birincil anahtarı olmayan uzak tablolarda ve view'larda satır sırası sunucuya bağlıdır.
