# Telegram Takas Botu

Aiogram 3 ve PostgreSQL kullanan Telegram içerik takas botu.

## Kurulum

Python 3.11 ile sanal ortam oluşturun, `requirements.txt` bağımlılıklarını yükleyin ve `.env.example` dosyasını örnek alarak `.env` oluşturun. `.env` ve erişim anahtarlarını paylaşmayın veya Git'e eklemeyin.

- `BOT_TOKEN`: Telegram bot tokenı.
- `ADMIN_ID`: yönetici Telegram kullanıcı kimliği.
- `DB_URL`: PostgreSQL bağlantı adresi.
- `CONTENT_GROUP_ID`: içerik arşivi grubu.
- `LOG_CHANNEL_ID`: moderasyon bildirimleri.
- `SUPPORT_GROUP_ID`: destek grubu.

Botun ilgili gruplarda mesaj gönderme, mesajları silme ve ihtiyaç duyulan diğer yönetici yetkileri bulunmalıdır. Başlatma komutu `python main.py`.

## Sağlık ve test

`/health` HTTP sunucusunun ayakta olduğunu; `/ready` ayrıca veritabanına sorgu yapılabildiğini gösterir. Bu adresler Telegram polling ve mesaj tesliminin çalıştığını tek başına doğrulamaz.

`python -m unittest discover -s tests -v` birim testlerini çalıştırır. PostgreSQL entegrasyon testleri için `TAKAS_TEST_DATABASE_URL` ayrıca ayarlanmalıdır. Bu testler tabloları temizler; yalnızca localhost üzerindeki `takasbot_test` adlı ayrı bir test veritabanına izin verir. GitHub Actions PostgreSQL 16 üzerinde bu testleri de çalıştırır. Testler gerçek Telegram ödemesi veya canlı dağıtımı doğrulamaz.

## İşletim

Şema değişiklikleri başlangıçta uygulanır. Canlıya geçmeden önce veritabanı yedeğini ve dağıtım geri dönüş yolunu doğrulayın. `processed_payments` tablosu, bu sürümden sonra işlenen Stars ödemelerinin işlem kimliğini tutar; eski ödemeler için geriye dönük kayıt oluşturmaz. Ödeme ve teslimatlarda Telegram ile veritabanı iki ayrı sistemdir; beklenmedik süreç kapanmalarında kayıtların yönetici tarafından kontrol edilmesi gerekebilir.

VIP özel arşivinde haklar tüm kategoriler ve medya türleri için ortak 30 adettir. Mevcut VIP döneminde eski kategori sayaçlarında kullanılan haklar bu toplama dahil edilir. Haklar VIP başlangıcına göre 24 saatte bir yenilenir. Normal arşiv için mevcut 10 ücretsiz VIP çekim hakkı ayrıdır.

## Kuyruk ve moderasyon

Normal kullanıcılar için günlük en fazla 100 yükleme işlenir; aktif VIP üyelerde günlük yükleme limiti yoktur. Her kullanıcı için aynı anda bekleyen en fazla 1000 yükleme kabul edilir. Yüklemeler PostgreSQL kuyruğunda saklanır; sıradaki işlerin durumunu kullanıcı yükleme ekranındaki tamamla butonundan görebilir. Albümlerin tamamı gönderildikten sonra butona basılmalıdır.

Şikâyetler içerik ve kullanıcı bazında tekilleştirilir. Beş şikâyet eşiği yoktur. Çocuk istismarı şüphesiyle şikâyette içerik incelemeye kadar dağıtımdan çıkarılır. Diğer içeriklerde yetkili kararına göre işlem yapılır; spam nedeniyle durdurulan içerik arşivde pasif tutulur. Kurucu uygun içeriği kategori seçerek yeniden açabilir. Telegram'a önceden gönderilmiş kullanıcı kopyaları geri alınmaz.

Yönetici komutları: `/kuyruk_durum`, `/kuyruk_hatalar`, `/kuyruk_tekrar IS_NUMARASI` ve `/duyuru_durum DUYURU_KIMLIGI`. Duyurular da alıcı bazında kuyruğa kaydedilir. Ağ kesintisi Telegram'ın yanıtından hemen sonra olursa bazı mesajların tekrar gönderilmesi mümkündür. Kalıcı olarak başarısız işler elle tekrar sıraya alınabilir. İşlenmiş kuyruk kayıtları şu anda otomatik silinmez; veritabanı kullanımını takip edin.

Ödeme uzlaştırması bu sürümün ilk başlatıldığı andan itibaren Telegram Stars işlem geçmişini periyodik kontrol eder; o andan önceki ödemelere otomatik hak eklemez. İşlem geçmişi 10.000 kayıt sınırını aşarsa kontrol durur ve hata kaydı oluşur. Eski ödemeler ve hizmetin kullanılamadığı ilk geçiş anı ayrıca kontrol edilmelidir. Bu mekanizma henüz gerçek Stars işlemleriyle doğrulanmamıştır.

FSM oturum verisi PostgreSQL'de tutulur. Olay sıralama ve medya işlemlerinin eşzamanlılık kilitleri süreç içindedir: aynı botu birden fazla örnekte çalıştırmadan önce ortak olay kilidi ve çoklu örnek testleri gereklidir. Telegram'a içerik gönderimi ile PostgreSQL'e kayıt farklı sistemlerdir; süreç iki işlem arasında kapanırsa arşivde kayıtsız bir mesaj kalabilir. Kuyruk ve yedek/uzlaştırma prosedürleri bu durum göz önüne alınarak izlenmelidir.

## Panel, şikâyet ve kaldırma talepleri

Kurucu `/panel` komutundan veya ana menüdeki Yönetici Paneli butonundan günlük kayıtları ve kuyruk durumunu görebilir. Ödemeler Stars işlem kaydının işlendiği güne göre brüt olarak gösterilir; iadeler hesaplamadan düşülmez.

Şikâyet kartı sebepleri, önizleme butonunu ve son kararı gösterir. Destek menüsünden içerik kaldırma talebi gönderilebilir; kullanıcı taleplerinin durumunu görebilir. Yetkili karttan durumu günceller. Talebi sonuçlandırmak, ilgili medyayı otomatik olarak arşivden silmez; yetkili içeriği ayrıca bulup silmelidir.

Normal kullanıcıların botun özel sohbetinde aldığı medya için içerik koruması sürer; VIP teslimlerinde ve yönetici gruplarına gönderilen yeni mesajlarda bot bu korumayı uygulamaz. Grup veya kanalın kendi içerik koruma ayarı ayrıca etkili olabilir.

## Puan marketi ve yönetim merkezi

Kayıtlı toplam Stars harcamasındaki her tamamlanan 100 Stars, 50 puan kazandırır. İlk şema geçişinde mevcut `total_stars_spent` değeri kullanılır; `points_credited_steps` geçmiş kredilerin yeniden verilmesini önler. Mevcut toplam harcama kaydı eksik veya hatalıysa geçmiş puanlar da bu kayda göre hesaplanır. Stars iadelerinde puanın otomatik geri alınması henüz uygulanmamıştır.

Varsayılan puan ürünleri: 50 puan / 20 fotoğraf jetonu, 50 puan / 10 video jetonu, 300 puan / 3 gün VIP, 500 puan / 7 gün VIP ve 1.500 puan / 30 gün VIP. Mağaza fiyatları yönetim merkezinden değiştirilebilir. Onay ekranındaki fiyat 15 dakika geçerlidir; aynı onay ikinci kez uygulanmaz.

Kurucunun özel sohbetindeki `/panel` → Yönetim Merkezi bölümünden kupon oluşturma/düzenleme/açma/kapatma, Stars ve puan fiyatları, zorunlu katılım, genel limitler, kullanıcı jeton/çark/VIP değişiklikleri, yükleme limiti ve sayaç sıfırlama, VIP günlük limitine kişisel ekleme/çıkarma ve kullanım sıfırlama yönetilir. VIP günlük hak ekle/çıkar işlemi geçici tek seferlik hak değildir; kullanıcıya her gün uygulanan kişisel farktır. Yükleme limiti `-1` verilerek sistem varsayılanına döndürülebilir; `0` o kullanıcı için yüklemeyi durdurur. Paneldeki işlemler `admin_audit` tablosunda tutulur. Duyuru, önizleme ve açık onaydan sonra sıraya alınır.

## Yedekleme ve yeni yönetim ekranları

Yedek görevi her gün Türkiye saatiyle tüm erişilebilir PostgreSQL şemalarının mantıksal yedeğini almaya çalışır; roller ve ayrıcalıklar dışlanır. Sunucu çalışmıyorsa sonraki açılışta o günün yedeğini dener. Sunucuda PostgreSQL sunucusuyla uyumlu `pg_dump` ve `pg_restore` araçları bulunmalıdır; `PG_DUMP_PATH` ile araca giden yol belirtilebilir. Arşivin listelenebilmesi kontrol edilir, ancak bu işlem geri yükleme testi değildir. Yedek, içerik forumunda oluşturulan yedek konusuna gönderilir ve grup erişimi olan kişilerce indirilebilir. Veritabanındaki kayıtlar yedeklenir, Telegram medya dosyaları yedeğe dahil değildir. 49 MB üzerindeki dosyalar gönderilmeyip hata olarak kaydedilir. Yedek durumu yönetim merkezinden görülebilir; servis uykudayken tam saat garantisi yoktur.

Kurucu yönetim merkezinde kuyruk hata sınıfları, son şikâyetler, kategori stok sayıları, sistem durumu ve yetkili işlemleri görülebilir. Sağlık ekranındaki Telegram bilgisi bu süreçteki son `getUpdates` isteğini gösterir; gerçek mesaj teslimini veya diğer süreçleri kanıtlamaz. Destek yetkisi kullanıcı kaydında ayrı tutulur. Ana menü özet, profil ve ödül ekranlarına ayrılmıştır; işlem geçmişi yalnızca kayıtlı hareketleri gösterir.

`/monitor` bağımsız bir izleyiciye yalnız 200/503 durum kodu döndürür: veritabanı, aynı süreçte son polling isteği ve kuyruk döngüsü kontrol edilir. Bu adresi dış izleme servisine bağlamak ve bildirim alıcılarını ayarlamak ayrıca gerekir. Son yedi günlük kategori teslimleri, hâlâ kayıtlı medyanın bugünkü kategorisine göre sayılır; silinmiş veya taşınmış medya tarihsel sayıları eksik/değişik gösterebilir. İçeriği tükenen kullanıcı sayacı bu sürümden itibaren kaydedilir.
