import asyncpg
import logging

logger = logging.getLogger(__name__)

async def init_connection(conn):
    try:
        await conn.execute("SET TIME ZONE 'Europe/Istanbul';")
    except Exception:
        pass

async def create_pool(db_url: str):
    logger.info("Veritabanı bağlantı havuzu oluşturuluyor...")
    return await asyncpg.create_pool(
        db_url,
        init=init_connection,
        min_size=0,                          # boşta bağlantı tutma -> Neon uykuya geçebilsin
        max_size=5,
        max_inactive_connection_lifetime=60, # 60 sn boşta kalan bağlantıyı kapat
        statement_cache_size=0,              # Neon pooler (PgBouncer) uyumluluğu
    )

async def init_db(pool):
    async with pool.acquire() as conn:
        logger.info("Veritabanı tabloları kontrol ediliyor/oluşturuluyor...")
        # Kullanıcılar tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                normal_photo_tokens INTEGER DEFAULT 0,
                normal_video_tokens INTEGER DEFAULT 0,
                nsfw_photo_tokens INTEGER DEFAULT 0,
                nsfw_video_tokens INTEGER DEFAULT 0,
                warnings INTEGER DEFAULT 0,
                is_banned BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Hash (Kopya Engelleme) tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS media_hashes (
                id SERIAL PRIMARY KEY,
                file_hash TEXT UNIQUE NOT NULL,
                uploader_id BIGINT NOT NULL,
                message_id INTEGER,
                category TEXT,
                main_category TEXT,
                phash TEXT,
                media_type TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # İşlem Geçmişi Tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS transaction_logs (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                action_type TEXT NOT NULL,
                amount INTEGER NOT NULL,
                description TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        try:
            await conn.execute('ALTER TABLE media_hashes ADD COLUMN phash TEXT;')
        except asyncpg.exceptions.DuplicateColumnError:
            pass
            
        try:
            await conn.execute('ALTER TABLE media_hashes ADD COLUMN media_type TEXT DEFAULT \'photo\';')
        except asyncpg.exceptions.DuplicateColumnError:
            pass
            
        try:
            await conn.execute('ALTER TABLE users RENAME COLUMN tokens TO normal_photo_tokens;')
        except Exception:
            pass
        try:
            await conn.execute('ALTER TABLE users RENAME COLUMN photo_tokens TO normal_photo_tokens;')
        except Exception:
            pass
        try:
            await conn.execute('ALTER TABLE users RENAME COLUMN video_tokens TO normal_video_tokens;')
        except Exception:
            pass
            
        for col_query in [
            'ALTER TABLE users ADD COLUMN nsfw_photo_tokens INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN nsfw_video_tokens INTEGER DEFAULT 0;',
            'ALTER TABLE media_hashes ADD COLUMN main_category TEXT;',
            'ALTER TABLE pending_media ADD COLUMN main_category TEXT;'
        ]:
            try:
                await conn.execute(col_query)
            except Exception:
                pass
                
        try:
            await conn.execute('ALTER TABLE users ADD COLUMN is_mod BOOLEAN DEFAULT FALSE;')
        except asyncpg.exceptions.DuplicateColumnError:
            pass
            
        for col_query in [
            'ALTER TABLE users ADD COLUMN vip_until TIMESTAMP;',
            'ALTER TABLE users ADD COLUMN vip_pulls_today INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN last_vip_pull_date DATE;',
            'ALTER TABLE users ADD COLUMN referral_count INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN total_stars_spent INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN uploads_today INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN last_upload_date DATE;',
            'ALTER TABLE users ADD COLUMN free_pulls_today INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN last_free_pull_date DATE;',
            'ALTER TABLE users ADD COLUMN vip_started_at TIMESTAMP;',
            'ALTER TABLE users ADD COLUMN last_vip_pull_day INTEGER DEFAULT -1;',
            'ALTER TABLE users ADD COLUMN last_free_pull_day INTEGER DEFAULT -1;',
            'ALTER TABLE users ADD COLUMN nsfw_photo_points INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN nsfw_video_points INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN last_daily_claim DATE;',
            'ALTER TABLE users ADD COLUMN daily_streak INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN last_wheel_spin DATE;',
            'ALTER TABLE users ADD COLUMN extra_wheel_spins INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN rewarded_ref_spins INTEGER DEFAULT 0;',
            'ALTER TABLE media_hashes ADD COLUMN likes INTEGER DEFAULT 0;',
            'ALTER TABLE media_hashes ADD COLUMN dislikes INTEGER DEFAULT 0;',
            'ALTER TABLE media_hashes ADD COLUMN rewarded_likes INTEGER DEFAULT 0;',
            'ALTER TABLE users ADD COLUMN is_active BOOLEAN DEFAULT TRUE;',
            'ALTER TABLE users ADD COLUMN last_activity_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;',
            'ALTER TABLE users ADD COLUMN last_winback_at TIMESTAMP;'
        ]:
            try:
                await conn.execute(col_query)
            except Exception:
                pass

        # Geçmiş referanslara geriye dönük Jackpot haklarını tanımla (Her 3 ref = 1 hak)
        try:
            res = await conn.execute('''
                UPDATE users 
                SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + ((COALESCE(referral_count, 0) / 3) - COALESCE(rewarded_ref_spins, 0)),
                    rewarded_ref_spins = (COALESCE(referral_count, 0) / 3)
                WHERE COALESCE(referral_count, 0) >= 3 
                  AND (COALESCE(referral_count, 0) / 3) > COALESCE(rewarded_ref_spins, 0)
            ''')
            logger.info(f"Referans geçmişi Jackpot senkronizasyonu: {res}")
        except Exception as e:
            logger.error(f"Geçmiş referans jackpot hakkı tanımlama hatası: {e}")

        await conn.execute('''
            CREATE TABLE IF NOT EXISTS vip_media_hashes (
                id SERIAL PRIMARY KEY,
                file_hash TEXT UNIQUE NOT NULL,
                message_id INTEGER NOT NULL,
                media_type TEXT,
                category TEXT,
                phash TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        for col_q in [
            'ALTER TABLE vip_media_hashes ADD COLUMN category TEXT;',
            'ALTER TABLE vip_media_hashes ADD COLUMN phash TEXT;'
        ]:
            try:
                await conn.execute(col_q)
            except Exception:
                pass

        # Kullanıcı VIP Kategori Bazlı Çekim Hakları Tablosu (Her kategori günde 3 foto, 3 video)
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS user_vip_category_pulls (
                user_id BIGINT NOT NULL,
                category TEXT NOT NULL,
                photo_pulls_today INTEGER DEFAULT 0,
                video_pulls_today INTEGER DEFAULT 0,
                pulls_today INTEGER DEFAULT 0,
                last_pull_date DATE DEFAULT CURRENT_DATE,
                last_pull_vip_day INTEGER DEFAULT -1,
                PRIMARY KEY (user_id, category)
            )
        ''')
        for col_q in [
            'ALTER TABLE user_vip_category_pulls ADD COLUMN IF NOT EXISTS photo_pulls_today INTEGER DEFAULT 0;',
            'ALTER TABLE user_vip_category_pulls ADD COLUMN IF NOT EXISTS video_pulls_today INTEGER DEFAULT 0;',
            'ALTER TABLE user_vip_category_pulls ADD COLUMN IF NOT EXISTS last_pull_vip_day INTEGER DEFAULT -1;',
            'ALTER TABLE user_vip_category_pulls ADD COLUMN IF NOT EXISTS last_pull_date DATE DEFAULT CURRENT_DATE;'
        ]:
            try:
                await conn.execute(col_q)
            except Exception:
                pass
            
        try:
            await conn.execute('ALTER TABLE users ADD COLUMN trust_score INTEGER DEFAULT 0;')
        except asyncpg.exceptions.DuplicateColumnError:
            pass
            
        # Onay Bekleyen İçerikler Tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS pending_media (
                id SERIAL PRIMARY KEY,
                file_hash TEXT,
                file_id TEXT,
                media_type TEXT,
                uploader_id BIGINT,
                category TEXT,
                main_category TEXT,
                phash TEXT,
                group_id TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
            
        # Görülen İçerikler tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS user_seen_media (
                user_id BIGINT,
                message_id INTEGER,
                seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, message_id)
            )
        ''')
        
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS promo_codes (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                max_uses INTEGER NOT NULL,
                current_uses INTEGER DEFAULT 0,
                photo_reward INTEGER DEFAULT 0,
                video_reward INTEGER DEFAULT 0,
                vip_days INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT NOW()
            )
        ''')
        
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS user_promo_codes (
                user_id BIGINT,
                code VARCHAR(50),
                used_at TIMESTAMP DEFAULT NOW(),
                PRIMARY KEY (user_id, code)
            )
        ''')
        
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS tickets (
                user_id BIGINT PRIMARY KEY,
                thread_id BIGINT NOT NULL,
                is_closed BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        try:
            await conn.execute('ALTER TABLE tickets ADD COLUMN is_closed BOOLEAN DEFAULT FALSE;')
        except Exception:
            pass
            
        # Kategori Konu Başlıkları (Forum Topics) Tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS category_topics (
                category TEXT NOT NULL,
                main_category TEXT NOT NULL DEFAULT 'nsfw',
                thread_id BIGINT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (category, main_category)
            )
        ''')
        
        # Medya Beğeni/Beğenmeme (Reactions) Tablosu
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS media_reactions (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                message_id INTEGER NOT NULL,
                reaction_type VARCHAR(10) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (user_id, message_id)
            )
        ''')
        
        # Performans İndeksleri (15k+ medya optimizasyonu)
        for idx_query in [
            'CREATE INDEX IF NOT EXISTS idx_media_hashes_cat_type ON media_hashes(category, media_type, main_category);',
            'CREATE INDEX IF NOT EXISTS idx_media_hashes_uploader ON media_hashes(uploader_id);',
            'CREATE INDEX IF NOT EXISTS idx_media_hashes_msg_id ON media_hashes(message_id);',
            'CREATE INDEX IF NOT EXISTS idx_user_seen_user_msg ON user_seen_media(user_id, message_id);',
            'CREATE INDEX IF NOT EXISTS idx_users_active_activity ON users(is_active, last_activity_at);',
            'CREATE INDEX IF NOT EXISTS idx_vip_media_cat ON vip_media_hashes(category);',
            'CREATE INDEX IF NOT EXISTS idx_user_vip_cat_pulls ON user_vip_category_pulls(user_id, category);'
        ]:
            try:
                await conn.execute(idx_query)
            except Exception:
                pass

        logger.info("Veritabanı hazır!")
