# SQLite Workbench 0.4.0 · Drive ve Gmail kurulumu

**Yedekler Google Drive’a gider.** Google Cloud Console yalnızca uygulamanın Google ile giriş ayarını tanımlar. Depolama alanı, sunucu veya servis hesabı oluşturmayın. Uygulama çevrimdışı da çalışır.

## 1. Geliştirici kurulumu

Ekipte bir kişi bu adımları bir kez uygular. Beş kişinin ayrı proje açması gerekmez.

1. [Google Cloud Console](https://console.cloud.google.com/projectcreate) içinde **SQLite Workbench** adlı bir proje oluşturun. Sonraki ekranlarda üst çubukta bu projeyi seçin.
2. [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com) ve [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) sayfalarında **Enable / Etkinleştir** düğmesine basın.
3. [Google Auth Platform](https://console.cloud.google.com/auth/overview) içinde **Get started** adımını açın. Uygulama adı, destek e-postası ve geliştirici iletişim adresini girin. Farklı kişisel hesaplarla test için **External** seçin.
4. [Audience](https://console.cloud.google.com/auth/audience) bölümünde **Testing** aşamasında kalın. **Test users → Add users** ile kendi Google hesabınızı ve test edecek ekip üyelerinin hesaplarını ekleyin.
5. [Data Access](https://console.cloud.google.com/auth/scopes) içinde **Add or remove scopes** üzerinden aşağıdaki izinleri ekleyin.

| İzin | Amaç |
|---|---|
| `openid` | Hesapları Google’ın benzersiz kullanıcı kimliğiyle ayırmak |
| `https://www.googleapis.com/auth/userinfo.email` | Bağlı adresi göstermek ve alıcıyı doğrulamak |
| `https://www.googleapis.com/auth/drive.file` | Uygulamanın oluşturduğu yedeği yazmak ve geri indirmek |
| `https://www.googleapis.com/auth/gmail.send` | Kullanıcı isterse kendi adresine yedek göndermek |

6. [Clients](https://console.cloud.google.com/auth/clients) içinde **Create client → Desktop app** seçin. Örneğin **SQLite Workbench Desktop** adını kullanın. **Create** ile oluşturup JSON’u indirin. Web uygulaması veya servis hesabı dosyası bu akışa uymaz.
7. **Kendi bilgisayarınızda** sağ üstteki **Google ile giriş → Geliştirici ayarı · JSON seç** üzerinden indirdiğiniz dosyayı tanımlayın. Uygulama seçtiğiniz dosyanın yolunu hatırlar. Dosyayı sonradan taşımayın.
8. **Özel ekip paketi için** yalnızca bu masaüstü istemcisinin JSON dosyasını `oauth_client.json` adıyla `SQLiteWorkbench.exe` yanına koyun. Temiz uygulama klasörünü ZIP olarak yalnızca test ekibine dağıtın. Uygulama aynı klasördeki yapılandırmayı otomatik bulur. Kişisel OAuth belirteçlerini, gerçek veritabanlarını veya kullanıcı ayarlarını pakete koymayın. İstemci dosyasını herkese açık GitHub deposuna, sürüm ZIP’ine ya da sohbete yüklemeyin.

Google’ın [izin ekranı rehberi](https://developers.google.com/workspace/guides/configure-oauth-consent), [masaüstü OAuth akışı](https://developers.google.com/identity/protocols/oauth2/native-app) ve [Drive istemcisi oluşturma adımları](https://developers.google.com/workspace/drive/api/quickstart/python) ekrandaki ayarları açıklar.

## 2. Her ekip üyesinin yapacağı işlem

1. ZIP’in tamamını çıkarın. `SQLiteWorkbench.exe` dosyasını açın. **Google ile giriş** düğmesine basın.
2. Kapanışta e-posta istiyorsanız **Gmail gönderim iznini de iste** kutusunu seçin. Tarayıcıda kendi hesabınızı seçip uygulama adını ve izinleri kontrol edin. Şifreyi yalnızca Google’ın giriş ekranında girin.
3. İlk deneme için örnek `bookstore.db` dosyasını kopyalayıp kopyayı açın. Sağ üstteki e-posta adresine tıklayın.
4. **Drive yedekleme aralığı** olarak **15 dakika**, **30 dakika** veya **1 saat** seçin. Gmail için çıkış kutusunu işaretleyin. **Kaydet** düğmesine basın.
5. Beklemeden test etmek için aynı menüde **Şimdi Drive’a yedekle** seçeneğine basın. Drive’da **SQLite Workbench** klasörünü ve `.db.zip` dosyasını kontrol edin. **Yedeği yeni dosyaya indir** ile farklı bir dosyaya dönün. Örnekte `SELECT count(*) FROM books;` sonucunun 14 olduğunu doğrulayın.
6. Bir SQL sekmesine bir şey yazın ve ana pencereyi kapatın. **İptal** çıkışı durdurmalı. Yeniden kapatıp sorgu ve varsa veri değişiklikleri için karar verin. Ardından Gmail sorusundaki adresi, dosyayı ve süreyi kontrol edin. **Evet** kendi adresinize gönderir, **Hayır** göndermeden çıkar, **İptal** uygulamayı açık tutar.
7. Gmail’de **Gönderilenler** klasöründen ZIP ekini, açılış saatini, uygulamadaki hesap oturumunun başlangıcını, çıkış isteği zamanını ve toplam açık kalma süresini kontrol edin. Süreye uygulamanın boşta kaldığı zaman da dahildir.

## Neler yedeklenir?

- Yalnızca seçili hesapta yedeklemeyi açtığınız ve o anda açık olan dosya tabanlı SQLite veritabanı. SQL sekmeleri, ayrı SQL dosyaları ve proje dosyaları ZIP’e girmez. ZIP ayrıca şifrelenmez. Özel verileri içeren dosyalarda yedeklemeyi açmadan önce paylaşım izinlerini kontrol edin.
- Drive, aynı yerel dosya yolu için son ZIP’i günceller. Paylaşılmış hedef klasöre veya dosyaya yazmayı durdurur. Her yeni dosya yolu ve hesap için varsayılan ayar kapalıdır. Bu işlem iki yönlü senkronizasyon yapmaz.
- Açık bir veritabanı işlemi varsa Drive bekler. Önce **Kaydet** veya **Geri al** seçin. Bağlantı kesilirse uygulama aynı dosya açık ve zamanlayıcı etkin olduğu sürece bir dakika sonra yeniden dener. Uygulama kapalıyken yükleme yapılmaz.
- Gmail yalnızca normal uygulama kapanışında, dosya açık ve izin etkinse sorulur. Uygulama 17 MB’tan büyük ZIP’leri Gmail’e eklemez. Gönderim doğrulanamazsa pencere açık kalır. Yeniden denemeden önce Gmail’i kontrol edin.
- Hesap belirteci işletim sisteminin anahtarlığında saklanır. Profil menüsünden çıkış yaparak bu bilgisayardaki belirteci kaldırabilirsiniz. İsterseniz [Google hesap bağlantılarında](https://myaccount.google.com/connections) izni de kaldırın. Yerel veritabanları ve önceki Drive kopyaları silinmez.
- Google giriş sırasında kısa süreliğine yalnızca bu bilgisayarda bir geri dönüş adresi açar. Oturum sonunda uygulama ayrı bir sunucu çalıştırmaz.

## Bağlantı sorunları

- **Access blocked / 403** görürseniz doğru projenin test kullanıcılarını, etkin API’lerini ve seçtiğiniz hesabı kontrol edin. Kurumsal hesaplarda okul yöneticisi izinleri sınırlandırabilir.
- Google’ın [test modu kuralları](https://developers.google.com/identity/protocols/oauth2) nedeniyle bu izinlerle yenileme belirteci yedi gün sonra sona erebilir. Oturumu kapatıp yeniden giriş yapın. Test projesi kurulumu bir kez yapılır, hesap yeniden onayı ayrıca istenebilir.
- [Gmail gönderim izni](https://developers.google.com/workspace/gmail/api/auth/scopes) hassas kapsamdır. Test kullanıcıları dışına dağıtımda Google doğrulama gerekliliklerini ayrıca inceleyin.
