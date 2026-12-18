# Canlıya geçiş notları

Bu dosya yerel test ve dağıtım hazırlığı içindir. Hazırlanması canlı botu değiştirmez.

## Güncel değişiklikler için kontrol

- Duyuru için hem panelin önizleme/onay yolu hem `/duyuru` komutu PostgreSQL entegrasyon testinde gerçek kuyruğa kayıt ve sahte Telegram gönderimiyle doğrulanır. JSON oluşturulurken duyuru metni açıkça `text` türündedir; aksi durumda PostgreSQL `$2` parametresinin türünü belirleyemeyip iki yoldan da gönderimi engeller. Testler gerçek kullanıcılara duyuru göndermez.
- PostgreSQL 17'de tam yedek arşivinden `public` uygulama şeması ayrı, geçici bir veritabanına geri yüklenerek doğrulandı. Tam Supabase yedeğinin bütün şemaları yerelde denendi ancak `supabase_vault` uzantısı eksik olduğu için doğrulanamadı; sağlayıcı uyumlu ortam gerekir.
- Yeni yedek görevi için Render üzerinde uyumlu `pg_dump` ve `pg_restore` varlığı doğrulanmalıdır; eksikse otomatik yedek çalışmaz. Yedek dosyasının listelenmesi, ayrı bir veritabanına geri yükleme testinin yerine geçmez.
- Beş şikâyetle otomatik durdurma kaldırılmıştır. Hassas şikâyette geçici durdurma devam eder. Önceki bölümlerdeki beş şikâyet testine ilişkin ifadeler tarihsel test bilgisi olarak değerlendirilmelidir.
- Yedek Telegram havuz grubuna gönderilir ve o gruba erişenlerin indirebileceği veritabanı bilgilerini içerir. Telegram medya dosyaları PostgreSQL yedeğinin içinde değildir.

## Doğrulananlar

- Ayrı bir yerel PostgreSQL 16 veritabanında eski şemadan örnek geçiş ve mevcut verilerin korunması test edildi. Kullanıcı başına eşzamanlı indirme, yinelenen ödeme/yükleme, beş farklı şikâyet, kuyruk kiralama/kurtarma, oturum verisi ve bot başlangıç/kapanış test edildi.
- Python 3.11.9 ile test edildi; sabitlenmiş paketlerin Linux x86-64 Python 3.11 paketleri indirilebildi. Bu, Render üzerinde gerçek bir derleme/deploy testi değildir.
- Yalnızca bu projeye ayrılmış `takasbot_test` adlı yerel veritabanı entegrasyon testlerinde kullanılabilir; testler o veritabanındaki tabloları temizler.
- 20.000 örnek bekleyen işte ilk kuyruk işi sorgusu optimize edildi. Ayrı örnek 15.000 medya/5.000 görülmüş medya verisinde çekim sorgusu yerel olarak ölçüldü. Bu ölçümler Render üretim yük testi değildir.

## Canlıya almadan önce açık kalanlar

- Ayrı bir Telegram test botu ve özel test gruplarıyla yükleme, indirme, şikâyet kararları, pasife alma ve geri açma, kuyruğun yeniden başlatılması ve yöneticinin bildirimlerini uçtan uca deneyin. Gerçek veya test Stars ödemesinde ödeme kaydı ve uzlaştırmayı ayrıca doğrulayın.
- Canlı PostgreSQL'in geri yüklenebilir bir yedeğini ve Render'da mevcut sürüme dönüş yolunu doğrulayın. Şema güncellemeleri ilk başlangıçta uygulanır; eski ödemelere otomatik hak eklenmez.
- Güncel ve gizli Render API anahtarı kullanın; sohbet içinde paylaşılmış eski anahtarın iptal edildiğini doğrulayın. Token veya veritabanı adresini loglara ve Git'e koymayın.
- Botu bir örnek olarak çalıştırın: FSM verisi kalıcı olsa da kullanıcı olayları ve medya eşzamanlılık kilitleri örnekler arasında paylaşılmaz.
- Yönetici VIP arşivine özel yükleme akışı hâlâ eski süreç içi kuyrukla çalışır. Normal kullanıcı yüklemeleri yeni kalıcı kuyruktadır.
- Telegram ile PostgreSQL arasındaki kesinleşme sınırında süreç kapanırsa bazı arşiv mesajları kayıtsız veya duyuru tekrar gönderilmiş olabilir; kesin olarak bir kez teslim garantisi yoktur. Kuyruk başarısızlarını ve işlem loglarını izleyin.
- Ödeme uzlaştırması 10.000 geçmiş kayıt sınırına ulaşırsa kontrolü tamamlayamaz; bu durumda checkpoint ilerlemez ve hata loglanır. Gerçek hesabın geçmiş büyüklüğü ve API sıralaması canlıya geçmeden ayrı test edilmelidir.

## Geçişten sonra

`/health` yalnız HTTP, `/ready` HTTP ve veritabanı bağlantısı sağlar; Telegram polling ve gerçek gönderimi tek başına doğrulamaz. Yöneticinin `/kuyruk_durum` ve `/kuyruk_hatalar` komutlarını, Render loglarını ve örnek kullanıcı akışını izlemesi gerekir. Gerektiğinde kodu önceki sürüme döndürün; yeni tabloları veya ödeme/işlem kayıtlarını silmeden önce yedekten dönüş ve veri uzlaştırması planlayın.

### Dış izleme — 13 Aralık 2026

Mevcut UptimeRobot HTTP monitörü `https://gagaragogo-userbot-prde.onrender.com/monitor` adresine bağlandı. Kontrol aralığı 300 saniye; bir e-posta bildirim alıcısı bağlı. API'de adres, UP durumu ve güncel yanıt süresi ölçümleri doğrulandı. Gerçek kesinti bildiriminin e-postaya ulaştığı ayrıca doğrulanmadı.

`/monitor`, veritabanı bağlantısı ile aynı süreçteki son başarılı Telegram `getUpdates` ve kuyruk döngüsü faaliyetini kontrol eder; 120 saniyeyi aşan faaliyet eksikliği veya son polling hatası 503 üretir. Gerçek kullanıcıya medya teslimini tek başına doğrulamaz. API anahtarlarını bu belgeye veya Git'e eklemeyin.
