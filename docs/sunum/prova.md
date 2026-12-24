# SQLite Workbench 0.3.3 sunum provası

**Hedef süre 10 dakika.** Bu dağılım sunum içindir. Herkes kendi kod katkısını ayrıca ve gerçeğe uygun biçimde anlatmalı.

## Açılış sorusu

“Kitapçının en yüksek gelir elde ettiği ay hangisi? Bunu görmek için yeni bir rapor programı açmamız gerekiyor mu?” İlk sorguda 12 ayı gösterin. Şubatta 8.294,80, nisanda 5.788,20 gelir görünüyor. Aradaki fark 2.506,60. Ardından bu veriyi nasıl sakladığınızı, ilişkileri ve kayıt düzenlemeyi anlatın.

## Dersten önce

Sunum bilgisayarında ZIP dosyasını tamamen çıkarın. Uygulama ile aynı klasördeki `_internal` dizinini koruyun. `bookstore.db` dosyasını `prova.db` adıyla kopyalayın. Canlı gösterimde bu kopyayı açın. Başlangıçta `books` tablosunda 14 satır olduğunu doğrulayın. Projeksiyonda okunabilirlik için Tercihler menüsünde yazı boyutunu kontrol edin. Sunum ve ekran görüntüleri internet olmadan da kullanılabilir.

### 1. Muhammet Birge · 0.00–2.40

“Bir kitapçı çalışanı yeni kitabı eklerken yazarın veritabanındaki numarasını bilmek zorunda mı? Biz SQLite Workbench ile yazarın adını seçebilmesini sağladık. Bugün hem bu kaydı hem de arkasında çalışan Python kodunu göstereceğiz.”

Uygulamayı açın. Veritabanı yapısında tabloları, görünümü ve tetikleyiciyi gösterin. Dosya menüsünden yeni bir veritabanı oluşturulabildiğini belirtin. Bir tablo tasarımı açarak SQL önizlemesini gösterin, İptal ile dönün.

“PySide6 kullanıcıdan değerleri alıyor. TableModel veriyi tablo görünümüne aktarıyor. Database sınıfı Python’un sqlite3 modülüyle bağlantıyı ve açık işlemi yönetiyor. Böylece veritabanı kodunu pencere açmadan sınayabiliyoruz.”

### 2. Mustafa Uysal · 2.40–5.00

Ctrl+Shift+D ile ilişki diyagramını açın. `authors.id` ve `books.author_id` arasındaki oku izleyin. Bir tabloyu sürükleyip okun hareket ettiğini gösterin. `order_items` üzerindeki iki PK işaretine dikkat çekin.

“Aynı siparişte birkaç kitap olabilir. Bir sipariş satırını belirlemek için kitap numarasıyla sipariş numarasını birlikte kullanıyoruz. Yalnızca sipariş numarasına bakarsak başka bir kitabın adedini değiştirebiliriz.”

Diyagramı kapatın. `books` tablosunda düzenleme penceresini açın. Başlık ile yazarın zorunlu olduğunu ve yıl kısıtını gösterip iptal edin.

### 3. Mirza German · 5.00–7.00

`books` tablosuna çift tıklayın. Yeni kayıt formunda **Sessiz Ev**, **Orhan Pamuk**, **1983** değerlerini kullanın. Formu kaydedin ve 15 satırı gösterin. Arama kutusuna Sessiz Ev yazıp tek sonucu gösterin. Aramayı temizleyin.

“Formdaki Kaydet, kaydı açık işleme ekliyor. Üst araç çubuğundaki Kaydet ise değişiklikleri kalıcı hale getiriyor. Şu anda Geri al dersek 14 kayda dönebiliriz.”

Geri al düğmesini kullanın. 14 satırı doğrulayın. Ana Kaydet düğmesine yanlışlıkla bastıysanız başlangıç dosyasının yeni bir kopyasıyla devam edin.

### 4. İlknur Alpnar · 7.00–8.45

SQL çalıştır sekmesinde `sunum.sql` dosyasını açın. İmleci ikinci sorgunun içine getirin ve Shift+F5 kullanın. Orhan Pamuk’un kitaplarını gösterin. Son sorguya geçip Shift+F5 ile aylık geliri alın. Grafik panelinde X eksenini Ay, Y eksenini Gelir, türü Sütun seçin.

“İlk sorguda yazar ve kitap bilgilerini JOIN ile birleştirdik. İkinci örnekte aylık gelir tablosundan on iki satır okuduk. Şubat ayında 8.294,8 ve nisan ayında 5.788,2 değerlerini görüyoruz. Bu sayılar örnek veriye aittir.”

Sonuçları aktar düğmesindeki CSV ve JSON seçeneklerini gösterin.

### 5. Egehan · 8.45–10.00

“Testlerde özellikle yanlış kayıt düzenleme ve veri kaybı risklerine odaklandık. Birleşik anahtar testinde aynı siparişe iki kitap bağlıyoruz. Birinin adedini değiştirdiğimizde diğerinin aynı kaldığını kontrol ediyoruz.”

Test raporunu ve geri yükleme örneğini açıklayın. Sonuç panelinin 10.000 satır sınırını belirtin. Soruları alın.

## 0.3.2 için kısa prova

- Mirza, tabloda aşağı kaydırdıkça yeni kayıtların yüklendiğini anlatır. Örnekte yalnızca 14 kitap var. Bin satırlık sınırı geçen otomatik testte bir kaydın numarası değişince bütün kayıtların tam bir kez göründüğünü kontrol ediyoruz.
- İlknur, grafik için `Kitapci.swproj` dosyasını açıp ilk sorguyu F5 ile çalıştırır. Bu proje salt okunur. Kayıt ekleme demosunda `prova.db` kullanılır.
- Egehan, sorguya bir boşluk ekler ve sekmeyi kapatmayı dener. İptal ile sorgunun korunduğunu gösterir. SQL dosyasını kaydetmek sorgu metnini saklar. Veritabanını kaydetmek ise bekleyen veri değişikliklerini kalıcı yapar.

## Olası sorular

**Excel dosyasını açabiliyor musunuz?** İlgili sayfayı CSV UTF-8 olarak kaydedip Dosya → İçe aktar → CSV dosyasından tablo yolunu kullanıyoruz. Önizlemede ayırıcıyı kontrol ediyoruz. Excel formülleri ve biçimleri taşınmıyor.

**NULL sıfır mı?** NULL bir değerin eksik olduğunu gösterir. Sıfır ise sayısal bir değerdir. Örneğin ortalama hesaplarken SQL, NULL değerleri hesaba katmaz.


1. **Neden SQLite?** Bir dosyada çalışan ilişkisel veritabanı sunduğu ve Python ile ek bir sunucu kurmadan kullanılabildiği için.
2. **Neden PySide6?** Model ve görünüm ayrımı, kenar panelleri ve sürüklenebilir diyagram için hazır Qt bileşenleri sağlıyor.
3. **Birincil ve yabancı anahtarın farkı nedir?** Birincil anahtar satırı tanımlar. Yabancı anahtar başka bir tablodaki geçerli anahtara başvurur.
4. **Veri değişikliği ne zaman kalıcı olur?** Ana Kaydet komutu commit çağırdığında veya SQL üzerinden COMMIT yürütüldüğünde.
5. **Savepoint ne işe yarar?** Bir işlem grubunun yalnızca başarısız bölümünü geri almamızı sağlar. Önceden bekleyen düzenlemeler korunur.
6. **Tabloya yeni kısıt nasıl ekleniyor?** Uygulama yeni tanımla geçici bir tablo oluşturur, verileri kopyalar ve bağlı nesneleri geri kurar. Hata olursa değişiklikleri geri alır.
7. **Büyük tablolar belleğe nasıl sığıyor?** Veri görünümü ilk 1.000 satırı getirir ve kaydırdıkça ek gruplar yükler. Sayma, genel arama ve tüm sütunu grafiğe aktarma yine maliyetli olabilir.
8. **CSV sütunları ters sıralıysa?** Başlıklı dosyada adlar eşleştirilir. Başlıksız dosya sıra üzerinden işlenir.
9. **SQL neden parametreli?** Form değerlerini SQL metninden ayrı iletiyoruz. Böylece kesme işareti içeren adlar da veri olarak doğru saklanıyor.
10. **İndeks kullanıldığını nasıl anlarsınız?** Sorgu planında SQLite’ın seçtiği erişim yöntemini inceleriz. Her sorgu için indeks kullanımı zorunlu değildir.
11. **Orijinal uygulamadan farkı nedir?** Bu proje Python ile geliştirilen bir ders uygulaması. Sürüklenebilir ilişki diyagramı ve kayıt formu var. Şifreli veritabanları kapsam dışında.
12. **Hangi hatayı nasıl düzelttiniz?** Önceden yeni kayıt boş değerlerle oluşturuluyordu. Şimdi tablo şemasından form üretiyoruz ve zorunlu alanlar dolduktan sonra INSERT çalışıyor.
13. **Testler geçtiği hâlde Windows paketi neden açılmadı?** PyInstaller, başka bir programın uyumsuz ICU kütüphanesini pakete eklemişti. Derlemede aranan klasörleri sınırladık. Ardından ZIP dosyasını ayrı bir klasöre çıkarıp EXE üzerinden kayıt ekleme, geri alma ve grafik çizme işlemlerini denedik.

## Gösterim aksarsa

- Grafik boşsa sorguyu yeniden çalıştırın, ardından Gelir kutusunu işaretleyin.
- Panel görünmüyorsa Görünüm menüsünü açın. Alt+0 pencere düzenini sıfırlar.
- Veritabanı salt okunursa yeni bir kopyayı normal açın.
- EXE çalışmazsa PowerPoint içindeki gerçek ekran görüntülerini kullanın. Önceden kurulu geliştirme ortamında `python -m sqlite_workbench prova.db` de çalışır.
