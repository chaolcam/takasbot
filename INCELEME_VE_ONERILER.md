# İnceleme ve öneri taslağı

Bu belge kaynak kodu incelemesine dayanır. Canlı PostgreSQL kayıtları, Telegram mesajları ve Render dağıtımı kontrol edilmemiştir. Bu öneriler uygulanmış özellikler değildir.

## Şikâyet ve silme

- Her şikâyet log kanalına ayrı bir kopya gönderiyor; aynı içeriğin daha önce gönderilmiş şikâyet mesajları silinme sonrasında kanalda kalıyor. Bu, aynı içerik için tekrar tekrar işlem yapıldığı izlenimini açıklayabilir; canlı kayıt olmadan kesin neden söylenemez (`handlers/moderation.py`).
- Medya kaydı silinince `file_hash` da kayboluyor. Aynı dosya daha sonra tekrar yüklenebilir; mevcut `file_unique_id` kontrolü ayrıca değiştirilmiş veya yeniden kodlanmış görsellerin benzerliğini garanti etmez (`handlers/upload.py`, `handlers/topic_ingestion.py`).
- Silme işlemi Telegram'da başarısız olursa hata bazı akışlarda gizleniyor; veritabanı ve Telegram arşivi farklı kalabilir. 10 beğenmeme durumunda ise yalnız veritabanı kaydı kaldırılıyor (`handlers/moderation.py`, `handlers/download.py`).
- Şikâyet loguna kopyalama başarısız olsa bile kullanıcıya şikâyetin alındığı söyleniyor; şikâyetler için kalıcı bir veritabanı kaydı yok.
- İncelenen moderasyon callback işleyicilerinde açık rol kontrolü görülmüyor. Erişimin grup/kanal üyeliğine dayanması yerine admin/moderatör kimliği her işlemin içinde doğrulanmalı (`handlers/moderation.py`).
- İçerik kullanıcıya kopyalanarak ulaştırıldığı için arşivden silinmesi, önceki kullanıcı sohbetlerinde zaten teslim edilmiş kopyaların silindiğini göstermez.

Öneri: Her içerik için tek şikâyet kaydı ve tek yönetici kartı; kullanıcı başına içerik başına en fazla bir aktif şikâyet. Beş farklı kullanıcı şikâyetinde yeni dağıtımı hemen durdur, yöneticiyi bilgilendir ve Telegram arşiv silme denemesinin sonucunu kaydet. Hata durumunda yeniden deneme ve yöneticinin geri yükleyebilmesi olsun. Aynı dosyanın tekrar yüklenmesini engellemek için silinen dosyaların kimliğini ayrı sakla. Yanlış şikâyetlerle kötüye kullanımı azaltmak için eşik farklı kullanıcılardan sayılmalı ve otomatik işlem kullanıcıyı otomatik yasaklamamalı. Mevcut kategorideki canlı içeriği ve geçmiş şikâyetleri etkileyecek geçiş ayrıca planlanmalı.

## Hız ve limitler

Kullanıcının önerisi: normal üyelere günde 100 yükleme, VIP için günlük sınırı kaldırma. Burada yükleme sınırı ile tek seferde içerik alma sınırı ayrı ayarlardır; ikisi karıştırılmamalıdır. VIP'e günlük sınır koymadan da Telegram hata/429 yanıtlarında bekleme, işlem kuyruğu, yeniden deneme ve kuyruk büyüklüğü koruması gerekir. Şu an yükleme kilidi süreç belleğinde ve yeniden başlatmada kayboluyor; birden fazla bot örneğinde ortak değil. Bu değişiklikler bu taslakta uygulanmadı.

İki saniyelik tüm butonlara uygulanan sabit bekleme yerelde kaldırıldı; yalnız aynı işlem sürerken aynı butonun yinelenmesi engelleniyor. Bu işlem tek süreç belleğinde çalışır; bütün finansal akışları birden fazla örnek arasında tek başına korumaz.

## Ek bulgular ve öneriler

- Promosyon kodunda kullanım hakkı kontrolü işlem kilidinden önce yapılıyor; eşzamanlı farklı kullanıcılar kodun maksimum kullanımını aşabilir (`handlers/user.py`). Günlük ödül ve çarkta da okuma ve güncelleme ayrı adımlar. Her ödül/limit için veritabanında koşullu güncelleme veya satır kilidi gerekli (`handlers/menu.py`).
- Kullanıcı yüklemesinde Telegram arşivine gönderim, veritabanı kaydı ve jeton ödülü ayrı işlemler. Arada hata veya kapanma olursa kayıt/ödül uyuşmazlığı olabilir (`handlers/upload.py`). Kalıcı işlem durumu ve uzlaştırma önerilir.
- Bot birden fazla örnekte çalışırsa bellekteki FSM oturumları, buton/yükleme korumaları ve işçiler paylaşılmaz. Ölçekleme yapılacaksa kalıcı oturum ve ortak kuyruk tasarlanmalı (`main.py`, `handlers/upload.py`).
- `ORDER BY RANDOM()` ve kullanıcıya göre görülmüş içerik filtrelemesi arşiv büyüdükçe yavaşlayabilir. Canlı sorgu planı ölçülmeden değişiklik yapılmamalı (`handlers/download.py`, `handlers/vip.py`).
- Duyuru işlemi bellekte çalışıyor; süreç durursa kaldığı yerden devam etmiyor (`handlers/admin.py`). Kalıcı kuyruk ve güvenilir tekrar deneme önerilir.
- Destek mesajı metni HTML olarak doğrudan yerleştiriliyor; kullanıcı metnindeki işaretler gönderim hatasına yol açabilir (`handlers/ticket.py`). Ayrıca destek grubunda kimlerin yanıt verebildiği kontrol edilmeli.
- `/health` yalnız web sürecini, yerelde eklenen `/ready` ise ayrıca veritabanını kontrol eder; ikisi de tek başına Telegram polling ve gerçek teslim sağlığını doğrulamaz.

Önerilen sıra: 1) ödeme ve teslim düzeltmelerini test ortamında doğrula; 2) moderatör yetkisi, tekilleştirilmiş şikâyet ve silme durumlarını tasarla; 3) hız/limit ve kuyrukları uygula; 4) diğer ödül ve promosyon yarışlarını, ardından izleme ve yük testlerini tamamla. Hiçbir değişiklik bu belgeyle canlıya gönderilmez.

---

## Yerel uygulama durumu

Planın uygulaması yerel çalışma ağacında hazırlanıyor. Şikâyet kayıtları ve karantina, işlem kuyruğu, normal/VIP yükleme sınırları, kalıcı FSM verisi, promosyon/günlük ödül/çark yarışları ve ödeme uzlaştırma kodu eklendi. Bu belge başlangıçtaki incelemenin kaydıdır; yukarıdaki "uygulanmadı" ifadeleri inceleme tarihindeki durumu anlatır. Güncel kurulum ve sınırlamalar için README'ye bakın. Ayrı yerel PostgreSQL ile kritik akışlar test edilmiştir. Gerçek Telegram ve Render üzerinde doğrulama yapılmamıştır; canlıya aktarılmamıştır.
