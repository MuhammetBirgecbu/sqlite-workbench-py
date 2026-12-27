<img src="docs/screenshots/logo.png" width="96" alt="SQLite Workbench">

# SQLite Workbench

**[Windows için indir · 0.4.4 ZIP](https://github.com/MuhammetBirgecbu/sqlite-workbench-py/releases/download/v0.4.4/SQLiteWorkbench-0.4.4-Windows.zip)** · [Windows sürümleri](https://github.com/MuhammetBirgecbu/sqlite-workbench-py/releases) · [Tema](#tema)

[![Windows ve Linux testleri](https://github.com/MuhammetBirgecbu/sqlite-workbench-py/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/MuhammetBirgecbu/sqlite-workbench-py/actions/workflows/tests.yml) · [MIT lisansı](LICENSE) · [Örnek sorgular](examples/sunum.sql)

SQLite Workbench, SQLite dosyalarını açmak, tablo tasarlamak ve kayıtları düzenlemek için geliştirdiğimiz bir masaüstü uygulaması. DB Browser for SQLite’ı örnek alarak Python ve PySide6 ile geliştirdik.

Örnek kitapçı veritabanında bir kitabı yazarına bağlayabilir, değişiklikleri kaydetmeden önce geri alabilir ve aylık satışları SQL sorgusundan grafiğe dönüştürebilirsiniz.

![Koyu temada SQL sorgusu ve aylık gelir grafiği](docs/screenshots/sql.png)

## 0.4.4 sürümündeki yenilikler

- **Tabloları birleştirme (İlknur):** *SQL çalıştır* sekmesindeki **Tablo Birleştir…** ile sorgu yazmadan JOIN oluşturun. Bağlantılar yabancı anahtarlardan önerilir, sorgu yazılırken canlı önizlenir. Aralarında yabancı anahtar olmayan tablolarda sütunları siz seçersiniz.
- **Şifreli veritabanları (Mirza):** SQLCipher 4 ve 3 dosyalarını açın, şifreleyin, parolasını değiştirin. [Ayrıntılar](#şifreli-sqlite-veritabanları-sqlcipher)
- **Donmalar giderildi.** Büyük tabloları açmak, sıralamak ve aramak pencereyi kilitlemez. Grafik yalnızca paneli görünürken çizilir.
- **Uzak bağlantılar** pencereyi dondurmaz ve bütün satırlar görünür. `SQL_ASCII` kodlamalı PostgreSQL veritabanları okunur; bağlantı formunda alışılmış kullanıcı adı (`postgres`, `root`) hazır gelir.
- **Veri güvenliği:** CSV aktarımı `00123` gibi değerleri korur. Yarıda kalan SQL dökümü eski dosyayı bozmaz. Yanlış şifre, bozuk dosya veya başarısız bağlantı açık veritabanını kapatmaz.

## 0.4.0 · Google Drive ve Gmail

[Google ile giriş ve ekip kurulumu](docs/google-drive.md) · Drive ve Gmail yedekleri yalnızca yerel SQLite dosyalarında kullanılabilir. Google hesabıyla gerçek aktarım için masaüstü OAuth istemcisi gerekir.

- Yedekleme isteğe bağlıdır. Sağ üstte Google hesabınızı bağlayın. Açık veritabanında e-posta adresinize tıklayıp **15 dakika**, **30 dakika** veya **1 saat** seçin. Aralığı değiştirdikten sonra **Kaydet** düğmesine basın.
- Drive son kaydedilmiş veritabanını ZIP olarak günceller. Bekleyen değişiklikler için önce uygulama içinde karar verin. Yeni bir dosya açtığınızda o dosyanın kendi ayarı geçerlidir.
- Gmail gönderim iznini ve çıkış seçeneğini açarsanız normal kapanışta önce kaydetme uyarıları görünür. Son adımda kendi adresinize ZIP ve süre özeti göndermeyi onaylayabilir, göndermeden çıkabilir veya kapanışı iptal edebilirsiniz.
- Uygulama verileri doğrudan Google’a gönderir. Üçüncü bir sunucuya ihtiyaç yoktur. Geliştirici istemci dosyası, kullanıcı belirteçleri ve kişisel veritabanları dağıtım arşivine dahil edilmez.

## Kurulum

### Windows paketi

1. Sürümler sayfasında `SQLiteWorkbench-0.4.4-Windows.zip` dosyasını seçin veya size verilen 0.4.4 ZIP paketini kullanın. GitHub’daki **Code → Download ZIP** seçeneği yalnızca kaynak kodunu indirir.
2. ZIP dosyasına sağ tıklayıp **Tümünü ayıkla** seçeneğini kullanın. Python kurmanız gerekmez.
3. Çıkan `SQLiteWorkbench` klasöründe `SQLiteWorkbench.exe` dosyasına çift tıklayın. `_internal` klasörünü EXE ile birlikte tutun.
4. **Proje aç** ile `Kitapci.swproj` dosyasını seçin. İlk sekmede **F5** ile aylık gelir grafiğini oluşturun. Bu proje örneği salt okunur açar.
5. Kayıt düzenlemek için `bookstore.db` dosyasını `demo.db` adıyla kopyalayın. Uygulamada **Ctrl+O** ile bu kopyayı açın.

### Tema

İlk açılışta açık tema seçilidir. **Üst araç çubuğu → Tema → Koyu** veya **Ayarlar → Koyu** yolunu izleyin. Tercihleri **Ctrl + virgül** ile de açabilirsiniz. Tema hemen değişir ve seçim o bilgisayarda saklanır. GitHub’ın görünüm ayarı uygulamayı etkilemez.

### Kaynak koddan çalıştırma

Python 3.10 veya üzeri ve SQLite 3.37 veya üzeri gerekir. Aşağıdaki komutlar Windows PowerShell içindir.

```powershell
git clone https://github.com/MuhammetBirgecbu/sqlite-workbench-py.git
cd sqlite-workbench-py
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item examples\bookstore.db demo.db
.\.venv\Scripts\python.exe -m sqlite_workbench demo.db
```

macOS ve Linux üzerinde aynı komutlarda Python yolu olarak `.venv/bin/python`, kopyalama için `cp examples/bookstore.db demo.db` kullanın. Klasörü taşırsanız sanal ortamı yeni konumda yeniden oluşturun.

### Türkçe / English

Üst çubukta **Türkçe → English** seçin. **Ayarlar → Dil** veya **Tercihler → Dil → Kaydet** de aynı işlemi yapar. Menüler ve araçlar hemen değişir. SQL sorguları, veriler ve proje sekmelerinin adları yazıldığı dilde kalır.

To switch languages, choose **English** in the toolbar or use **Settings → Language**. The change takes effect immediately and persists after you close the app.

![English interface](docs/screenshots/english.png)

## Yeni veritabanı

**Ctrl+N** ile yeni bir dosya adı seçin. Uygulama ilk tablo formunu açar. SQL ile çalışmak isterseniz formu iptal edip **SQL çalıştır** sekmesinde aşağıdaki örneği F5 ile çalıştırın. Kalıcı kayıt için ana araç çubuğundaki **Kaydet** düğmesini kullanın.

```sql
CREATE TABLE urun (id INTEGER PRIMARY KEY, ad TEXT NOT NULL);
CREATE TABLE satis (
    id INTEGER PRIMARY KEY,
    urun_id INTEGER NOT NULL REFERENCES urun(id),
    tarih TEXT NOT NULL,
    fiyat REAL NOT NULL CHECK (fiyat >= 0)
);
INSERT INTO urun VALUES (1, 'Defter');
INSERT INTO satis VALUES (1, 1, '2026-01-02', 30), (2, 1, '2026-02-03', 35);
SELECT substr(tarih, 1, 7) AS Ay, avg(fiyat) AS OrtalamaFiyat
FROM satis GROUP BY Ay ORDER BY Ay;
```

**Grafik** düğmesiyle sonucu açın. X ekseni zaman veya kategori, Y ekseni sayısal ölçüm içindir. Y listesindeki satırı tıklamak seçimi değiştirir. Sorgu sonucu ve tablo grafiği en fazla 10.000 satır gösterir. **İlişki diyagramı** (Ctrl+Shift+D) tabloların yabancı anahtarlarını çizer. **Şema** paneli nesneleri listeler.

## Kitapçı örneği

1. **Veritabanı yapısı** sekmesinden `books` tablosuna çift tıklayın. Örnek dosyada 14 kitap ve 8 yazar bulunur.
2. **Yeni kayıt** ile *Sessiz Ev* başlığını girin, yazar listesinden Orhan Pamuk’u seçin ve yıl olarak 1983 yazın. Formdaki Kaydet işlemi kaydı bekleyen değişikliklere ekler.
3. Arama kutusuna `Sessiz Ev` yazın. Filtreyi temizleyin. Ana araç çubuğundaki **Geri al** düğmesiyle ilk 14 kayda dönün. Kalıcı değişiklik için **Kaydet** veya Ctrl+S kullanın.
4. **İlişki diyagramı** düğmesiyle altı tabloyu ve dört yabancı anahtar ilişkisini inceleyin. Tabloları sürükleyebilir ve diyagramı PNG, PDF veya SVG olarak kaydedebilirsiniz.
5. **SQL çalıştır** sekmesinde [sunum sorgularını](examples/sunum.sql) açın. Son sorguyu çalıştırın. Grafik düğmesine basın. X için Ay ve Y için Gelir otomatik seçilir. Kitap fiyatlarının aylık ortalaması için Kitapci.swproj içindeki üçüncü sekmeyi kullanın. Bu hesap, sipariş adetlerini ve güncel katalog fiyatlarını kullanır.

| Veritabanı yapısı | Tablo tasarımı |
|---|---|
| ![Şema ağacı](docs/screenshots/structure.png) | ![Tablo tasarımı](docs/screenshots/design.png) |
| **Verilere göz at** | **Yeni kayıt** |
| ![Kitaplar](docs/screenshots/browse.png) | ![Yazar seçimi](docs/screenshots/record.png) |

![Kitapçı veritabanının ilişki diyagramı](docs/screenshots/diagram.png)

## Excel’den tablo aktarma

1. Excel’de aktarmak istediğiniz sayfayı **Farklı Kaydet → CSV UTF-8** ile kaydedin. Her sayfayı ayrı dosyaya çıkarın. Uygulama doğrudan `.xlsx` açmaz. CSV yalnızca hücre değerlerini taşır.
2. Yazılabilir bir veritabanı açın. **Dosya → İçe aktar → CSV dosyasından tablo** yolunu izleyin.
3. Önizlemede her alan ayrı bir sütunda görünmeli. Her şey tek sütundaysa ayırıcıyı noktalı virgül veya virgül olarak değiştirin. İlk satır sütun adlarını içeriyorsa başlık seçeneğini işaretleyin.
4. Yeni bir tablo adı girin. Aktardıktan sonra satırları ve ondalık sayıların türünü kontrol edin. **Kaydet** ile onaylayın veya **Geri al** ile bekleyen değişiklikleri iptal edin.

## 0.3.3 sürümündeki değişiklikler

Windows uygulaması, pencere ve başlangıç ekranı artık aynı logoyu kullanıyor. Açılışta ek bir animasyon yok. Uzun SQL sorgularında yaklaşık yarım saniye sonra açılan penceredeki **Durdur** düğmesiyle sorguyu kesebilirsiniz.

## 0.3.2 sürümündeki değişiklikler

- Hücreyi açıp kapatmak NULL değerini ve sayı hassasiyetini korur. Tam sayılar SQLite’ın işaretli 64 bit aralığında düzenlenebilir.
- Düzenlediğiniz SQL sekmesini kapatırken, proje değiştirirken veya uygulamadan çıkarken sorguyu dosyaya kaydedebilirsiniz. Veritabanını kaydetmek ayrı bir işlemdir.
- Değişmeyen tablo tasarımını onaylamak işlem başlatmaz. Yabancı anahtar denetimi açık kalır.
- Mirza German’ın [performans katkısı](https://github.com/MuhammetBirgecbu/sqlite-workbench-py/pull/1) büyük tabloları parçalar halinde okumayı ve JSON dosyasına satır satır yazmayı iyileştirdi. Anahtar değiştiğinde sayfalama yenilenir.
- SQL sonuçlarında BLOB değerleri CSV’ye onaltılık metin, JSON’a Base64 olarak yazılır. NULL, JSON’da `null`, CSV’de boş alan olur. CSV’de boş metin ile NULL ayrımı kaybolabilir.

## Uzak Veritabanları (PostgreSQL, MySQL, MariaDB)

`0.4.0` ile SQLite dosyalarının yanında **PostgreSQL**, **MySQL** ve **MariaDB** sunucularına da bağlanabilirsiniz.

1. Üst araç çubuğundan **Veritabanına bağlan…** (veya **Dosya → Veritabanına bağlan…**, `Ctrl+Shift+N`) penceresini açın.
2. Motor kartını seçin (**SQLite**, **PostgreSQL**, **MySQL**, **MariaDB**).
3. **Sunucu (Host)** veya **URL** (`postgresql://kullanici:sifre@host:5432/veritabani`) modunu kullanın.
4. **Bağlantıyı test et** ile bağlantıyı arka planda doğrulayın, isterseniz **Kaydet** ile profili saklayın ve **Bağlan**'a basın.

### Uzak Bağlantılarda Neler Var?
- **Şifre güvenliği:** Şifreler `keyring` üzerinden işletim sistemi şifre kasasında saklanır; düz metin `.ini` veya `.swproj` (v2) dosyalarına yazılmaz.
- **Şema ağacı ve PostgreSQL şema seçici:** Tablo, view, indeks, trigger ve yabancı anahtarlar (`pg_catalog` / `information_schema`) okunur; ER diyagramı uzak bağlantıda da çalışır.
- **Verilere göz at (salt okunur):** Filtre, arama, sıralama ve büyük tablolarda hızlı tahmini satır sayısı (`~satır`).
- **SQL çalıştır (asenkron):** Uzun sorgular arayüzü dondurmaz, **Durdur** butonu sorguyu sunucuda iptal eder. PostgreSQL'de otomatik `SAVEPOINT` ile hatalı komut önceki değişiklikleri bozmaz; MySQL/MariaDB'de bekleyen değişiklik varken DDL onayı sorulur.
- **Dışa aktarma:** CSV ve JSON aktarımı desteklenir.
- **SQLite'a özel özellikler:** Uzak bağlantılarda *Veritabanı ayarları (Pragmas)* sekmesi, tablo tasarımı, `VACUUM` ve SQL dump araçları gizlenir.

### Docker ile Canlı Uzak Testler
```powershell
docker compose -f docker/compose.test.yml up -d
$env:SW_TEST_PG_DSN="postgresql://sw_user:sw_password@localhost:5432/sw_test"
$env:SW_TEST_MYSQL_DSN="mysql://sw_user:sw_password@localhost:3306/sw_test"
$env:SW_TEST_MARIADB_DSN="mysql://sw_user:sw_password@localhost:3307/sw_test"
python -m pytest -m remote -v
```

## Şifreli SQLite Veritabanları (SQLCipher)

DB Browser for SQLite (SQLCipher) ile uyumlu AES-256 şifreli `.db` dosyaları desteklenir (**SQLCipher 4** ve **SQLCipher 3**):

- **Şifreleme yeni bir dosya oluşturur.** Şifresiz asıl dosya yerinde kalır; artık gerekmiyorsa kendiniz silin. **Unutulan parola geri getirilemez.**
- **Otomatik açılış:** Şifreli bir `.db` dosyası seçildiğinde şifre ve SQLCipher sürümü sorulur; isteğe bağlı **Şifreyi hatırla** seçeneği şifreyi `keyring` sistem kasasında saklar.
- **Araçlar menüsü:** *Veritabanını şifrele…*, *Şifreleme parolasını değiştir…* (`PRAGMA rekey`), *Şifresiz kopya olarak dışa aktar…* ve *Kayıtlı veritabanı şifresini unut*.
- **Güvenlik:** `PRAGMA key` ve `PRAGMA rekey` ile `ATTACH … KEY` ifadelerindeki parola **SQL Günlüğü**'nde `'***'` olarak görünür. Google Drive / Gmail yedekleri de şifre çözülmeden şifreli ZIP olarak alınır.

## Kullanım sınırları ve veri güvenliği

- **Dosya → Veritabanını yedekle** seçeneği bekleyen değişiklikler kapandıktan sonra yeni bir dosya oluşturur. Mevcut dosyanın üzerine yazmaz.
- Ana araç çubuğundaki Geri al, son kayıttan sonra bekleyen tüm değişiklikleri geri alır. SQL içinde açıkça çalıştırılan `COMMIT` değişiklikleri kalıcı hale getirir. Yalnızca güvendiğiniz SQL dosyalarını çalıştırın.
- Başlıklı CSV verilerini mevcut tabloya eklerken yazılabilir sütun adları eşleşmelidir. Başlıksız dosyalarda sıra önemlidir. Excel için UTF-8 BOM, gerektiğinde CP1254 seçilebilir.
- Veri tablosu satırları 1.000’lik gruplarla yükler. SQL sonuçlarında ilk 10.000 satır görünür. Sonuçların dışa aktarımı da bu satırlarla sınırlıdır. Tüm tablo için Dosya menüsünden dışa aktarın.
- Yeni kayıt formu tek sütunlu yabancı anahtar için ilk 500 seçeneği gösterir. Daha sonraki anahtarları elle yazabilirsiniz. Zorunlu alanlar yıldızlıdır.
- SSH tüneli desteklenmez. Uzak bağlantılarda *Verilere göz at* salt okunurdur. Bazı ayrıntılı uyarılar ve veritabanı hata metinleri İngilizce kalabilir.

## Kısayollar

| Kısayol | İşlev |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+Shift+O | Oluştur, aç veya salt okunur aç |
| Ctrl+Shift+N | Veritabanına bağlan (SQLite / PostgreSQL / MySQL / MariaDB) |
| Ctrl+S / Ctrl+W | Değişiklikleri kaydet veya veritabanını kapat |
| Ctrl+Shift+D | İlişki diyagramı |
| Alt+1 … Alt+4 | Ana sekmeler arasında geçiş |
| F5 | Veri tablosunu yenile veya SQL sekmesinde seçimi ya da tüm komutları çalıştır |
| Shift+F5 / Ctrl+Space | İmleçteki komutu çalıştır veya önerileri aç |
| Ctrl+Shift+S | SQL metnini farklı kaydet |
| Ctrl+C | SQL sonuçlarını sütun başlıklarıyla kopyala |

## Mimari ve testler

Uygulama mantığını, PySide6 arayüzünü, SQLite erişimini ve Matplotlib grafiklerini Python ile geliştirdik. `resources` altındaki QSS dosyaları tema kurallarını, SQL dosyaları örnek sorguları, JSON biçimindeki `.swproj` dosyaları ise proje ayarlarını içerir. Python’un `sqlite3` modülü SQLite motorunu kullanır.

`src/sqlite_workbench/core` bağlantıları, işlemleri, şema bilgisini ve dosya aktarımını yönetir. Bu katman Qt kullanmaz. `models` sorgu sonuçlarını ve düzenlenebilir tabloları Qt görünümlerine sunar. `ui` içinde sekmeler, iletişim kutuları ve paneller bulunur. `utils` kullanıcı ayarlarını, dili ve temayı yönetir.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/screenshots.py
.\.venv\Scripts\python.exe scripts/build_exe.py
```

[Test iş akışı](.github/workflows/tests.yml) her push ve pull request için Windows ve Linux üzerinde pytest çalıştıracak şekilde ayarlandı. PyInstaller çıktısı `dist` içinde yeni bir klasöre yazılır.

## Proje ekibi

**Python Programlama · 2026–2027 Güz**

| Ekip üyesi | Yaptıkları |
|---|---|
| Muhammet Birge | Projeyi yürüttü; arayüzü ve programın büyük kısmını yaptı |
| Egehan Hatipoğlu | Normal SQLite ile karşılaştırdı, eksikleri belirledi, kendi bilgisayarında test etti; şifreleme fikrini önerdi |
| Mustafa Uysal | Grubun koordinasyonunu yaptı; test etti ve fikir verdi |
| Mirza German | Büyük tablo performansı, PostgreSQL / MySQL / MariaDB bağlantıları, SQLCipher ile şifreleme |
| İlknur Alpnar | Tablo birleştirme (JOIN) aracı |
