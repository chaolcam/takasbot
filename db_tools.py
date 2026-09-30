import asyncio
import asyncpg
import config

async def main():
    print("\n" + "="*35)
    print("   VERİTABANI YÖNETİM ARACI")
    print("="*35)
    print("1: İzleme Geçmişini Temizle")
    print("   (Herkes eski resimleri tekrar çekebilir)\n")
    
    print("2: Sadece Havuzu (Resimleri) Sıfırla")
    print("   (Medyalar silinir ama üyelerin jetonları kalır)\n")
    
    print("3: HER ŞEYİ SIFIRLA (Fabrika Ayarları)")
    print("   (Jetonlar, Medyalar, Geçmiş... Sıfırdan DB)\n")
    
    print("q: Çıkış")
    print("="*35)
    
    choice = input("\nLütfen bir işlem seçin (1/2/3/q): ")
    
    if choice.lower() == 'q':
        print("Çıkış yapıldı.")
        return

    print("Veritabanına bağlanılıyor...")
    try:
        conn = await asyncpg.connect(config.DB_URL)
    except Exception as e:
        print(f"Bağlantı hatası: {e}")
        return

    try:
        if choice == '1':
            await conn.execute('TRUNCATE TABLE user_seen_media;')
            print("✅ BAŞARILI: İzleme geçmişi tamamen sıfırlandı!")
        elif choice == '2':
            # CASCADE sayesinde user_seen_media'daki kayıtlar da otomatik silinir
            await conn.execute('TRUNCATE TABLE media_hashes CASCADE;')
            await conn.execute('TRUNCATE TABLE vip_media_hashes CASCADE;')
            print("✅ BAŞARILI: Tüm içerikler (Normal ve VIP) silindi! Kullanıcı jetonları güvende.")
        elif choice == '3':
            # CASCADE ile users, media_hashes ve user_seen_media tertemiz olur
            await conn.execute('TRUNCATE TABLE users CASCADE;')
            await conn.execute('TRUNCATE TABLE vip_media_hashes CASCADE;')
            print("✅ BAŞARILI: Veritabanı FABRİKA AYARLARINA döndürüldü! Tertemiz 0'dan başlıyoruz.")
        else:
            print("❌ HATA: Geçersiz bir tuşa bastınız.")
    except Exception as e:
        print(f"❌ İşlem sırasında bir hata oluştu: {e}")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
