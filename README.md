# SQLite Workbench

**Python Programlama · 2026–2027 Güz**

DB Browser for SQLite temel alınarak geliştirilen masaüstü uygulaması. PySide6 ile tablo tasarlayın, kayıtları düzenleyin ve SQLite dosyanız üzerinde SQL çalıştırın. Arayüz varsayılan olarak Türkçedir. İngilizceye geçmek için **Düzen → Tercihler → Dil** yolunu izleyip uygulamayı yeniden başlatın.

![SQL sorgusu ve aylık gelir grafiği](docs/screenshots/sql.png)

## Başlangıç

Windows paketini kullanıyorsanız ZIP dosyasının tümünü çıkarın. `SQLiteWorkbench.exe` ile `_internal` aynı klasörde kalmalıdır. Örnek veritabanının bir kopyası üzerinde çalışın.

Kaynak koddan çalıştırmak için Python 3.10 veya üzeri ve SQLite 3.37 veya üzeri kullanın. Python 3.14 ile Windows üzerinde denendi.

```powershell
git clone https://github.com/MuhammetBirgecbu/sqlite-workbench-py.git
cd sqlite-workbench-py
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item examples\bookstore.db demo.db
.\.venv\Scripts\python.exe -m sqlite_workbench demo.db
```

macOS ve Linux üzerinde aynı komutlarda Python yolu olarak `.venv/bin/python`, kopyalama için `cp examples/bookstore.db demo.db` kullanın. Klasörü taşırsanız sanal ortamı yeni konumda yeniden oluşturun.

## Kitapçı örneği

1. **Veritabanı yapısı** sekmesinden `books` tablosuna çift tıklayın. Örnek dosyada 14 kitap ve 8 yazar bulunur.
2. **Yeni kayıt** ile *Sessiz Ev* başlığını girin, yazar listesinden Orhan Pamuk’u seçin ve yıl olarak 1983 yazın. Formdaki Kaydet işlemi kaydı bekleyen değişikliklere ekler.
3. Arama kutusuna `Sessiz Ev` yazın. Filtreyi temizleyin. Ana araç çubuğundaki **Geri al** düğmesiyle ilk 14 kayda dönün. Kalıcı değişiklik için **Kaydet** veya Ctrl+S kullanın.
4. **İlişki diyagramı** düğmesiyle altı tabloyu ve dört yabancı anahtar ilişkisini inceleyin. Tabloları sürükleyebilir ve diyagramı PNG, PDF veya SVG olarak kaydedebilirsiniz.
5. **SQL çalıştır** sekmesinde [sunum sorgularını](examples/sunum.sql) açın. Son sorguyu çalıştırın. Grafik panelinde X olarak Ay, Y olarak Gelir ve tür olarak Sütun seçin.

| Veritabanı yapısı | Tablo tasarımı |
|---|---|
| ![Şema ağacı](docs/screenshots/structure.png) | ![Tablo tasarımı](docs/screenshots/design.png) |
| **Verilere göz at** | **Yeni kayıt** |
| ![Kitaplar](docs/screenshots/browse.png) | ![Yazar seçimi](docs/screenshots/record.png) |

![Kitapçı veritabanının ilişki diyagramı](docs/screenshots/diagram.png)

## Kullanım sınırları ve veri güvenliği

- **Dosya → Veritabanını yedekle** seçeneği bekleyen değişiklikler kapandıktan sonra yeni bir dosya oluşturur. Mevcut dosyanın üzerine yazmaz.
- Ana araç çubuğundaki Geri al, son kayıttan sonra bekleyen tüm değişiklikleri geri alır. SQL içinde açıkça çalıştırılan `COMMIT` değişiklikleri kalıcı hale getirir. Yalnızca güvendiğiniz SQL dosyalarını çalıştırın.
- Başlıklı CSV verilerini mevcut tabloya eklerken yazılabilir sütun adları eşleşmelidir. Başlıksız dosyalarda sıra önemlidir. Excel için UTF-8 BOM, gerektiğinde CP1254 seçilebilir.
- Veri tablosu satırları 1.000’lik gruplarla yükler. SQL sonuçlarında ilk 10.000 satır görünür. Sonuçların dışa aktarımı da bu satırlarla sınırlıdır. Tüm tablo için Dosya menüsünden dışa aktarın.
- Yeni kayıt formu tek sütunlu yabancı anahtar için ilk 500 seçeneği gösterir. Daha sonraki anahtarları elle yazabilirsiniz. Zorunlu alanlar yıldızlıdır.
- Şifreli veritabanları ve uzak sunucular desteklenmez. Bazı ayrıntılı uyarılar ve SQLite hata metinleri İngilizce kalabilir.

## Kısayollar

| Kısayol | İşlev |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+Shift+O | Oluştur, aç veya salt okunur aç |
| Ctrl+S / Ctrl+W | Değişiklikleri kaydet veya veritabanını kapat |
| Ctrl+Shift+D | İlişki diyagramı |
| Alt+1 … Alt+4 | Ana sekmeler arasında geçiş |
| F5 | Veri tablosunu yenile veya SQL sekmesinde seçimi ya da tüm komutları çalıştır |
| Shift+F5 / Ctrl+Space | İmleçteki komutu çalıştır veya önerileri aç |
| Ctrl+Shift+S | SQL metnini farklı kaydet |
| Ctrl+C | SQL sonuçlarını sütun başlıklarıyla kopyala |

## Mimari ve testler

`src/sqlite_workbench/core` bağlantıları, işlemleri, şema bilgisini ve dosya aktarımını yönetir. Bu katman Qt kullanmaz. `models` sorgu sonuçlarını ve düzenlenebilir tabloları Qt görünümlerine sunar. `ui` içinde sekmeler, iletişim kutuları ve paneller bulunur. `utils` kullanıcı ayarlarını, dili ve temayı yönetir.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/screenshots.py
.\.venv\Scripts\python.exe scripts/build_exe.py
```

[Test iş akışı](.github/workflows/tests.yml) her push ve pull request için Windows ve Linux üzerinde pytest çalıştıracak şekilde ayarlandı. PyInstaller çıktısı `dist` içinde yeni bir klasöre yazılır.

## Ekip ve sunum

| Ekip üyesi | Sunum konusu |
|---|---|
| Muhammet Birge | Projenin amacı ve Python mimarisi |
| Mustafa Uysal | Tablo tasarımı ve ilişki diyagramı |
| Mirza German | Kayıt ekleme, arama ve geri alma |
| İlknur Alpnar | SQL ve satış grafiği |
| Egehan | Testler ve sonuç |

[Canlı gösterim ve soru-cevap](docs/sunum/prova.md) · [MIT lisansı](LICENSE)
