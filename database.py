import asyncpg
import logging

logger = logging.getLogger(__name__)

async def create_pool(db_url: str):
    logger.info("Veritabanı bağlantı havuzu oluşturuluyor...")
    return await asyncpg.create_pool(db_url)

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
            'ALTER TABLE users ADD COLUMN nsfw_video_points INTEGER DEFAULT 0;'
        ]:
            try:
                await conn.execute(col_query)
            except Exception:
                pass

        await conn.execute('''
            CREATE TABLE IF NOT EXISTS vip_media_hashes (
                id SERIAL PRIMARY KEY,
                file_hash TEXT UNIQUE NOT NULL,
                message_id INTEGER NOT NULL,
                media_type TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
            
        try:
            await conn.execute('ALTER TABLE users ADD COLUMN trust_score INTEGER DEFAULT 0;')
        except asyncpg.exceptions.DuplicateColumnError:
            pass
            
        # Onay Bekleyen İçerikler Tablosu (Güven Puanı < 5 olanlar için)
        await conn.execute('DROP TABLE IF EXISTS pending_media;')
        await conn.execute('''
            CREATE TABLE pending_media (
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
                thread_id BIGINT NOT NULL
            )
        ''')
        
        logger.info("Veritabanı hazır!")
