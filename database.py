import asyncpg
import logging

logger = logging.getLogger(__name__)

async def init_connection(conn):
    await conn.execute("SET TIME ZONE 'Europe/Istanbul';")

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
        
        # A charge ID is recorded in the same transaction as its entitlement.
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS processed_payments (
                charge_id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                payload TEXT NOT NULL,
                amount INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        await conn.execute('''
            CREATE TABLE IF NOT EXISTS payment_reconciliation (
                singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
                activated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('INSERT INTO payment_reconciliation (singleton) VALUES (TRUE) ON CONFLICT DO NOTHING')

        await conn.execute('ALTER TABLE media_hashes ADD COLUMN IF NOT EXISTS is_available BOOLEAN NOT NULL DEFAULT TRUE')
        await conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS is_support BOOLEAN NOT NULL DEFAULT FALSE')
        await conn.execute('''CREATE TABLE IF NOT EXISTS category_stockouts (
            user_id BIGINT NOT NULL, main_category TEXT NOT NULL, category TEXT NOT NULL,
            media_type TEXT NOT NULL, day DATE NOT NULL DEFAULT CURRENT_DATE,
            PRIMARY KEY(user_id,main_category,category,media_type,day)
        )''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS report_cases (
                message_id BIGINT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'open',
                card_message_id BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS media_reports (
                message_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                reason TEXT NOT NULL,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (message_id, user_id)
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS blocked_media_hashes (
                file_hash TEXT PRIMARY KEY,
                reason TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS background_jobs (
                id BIGSERIAL PRIMARY KEY,
                job_key TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL,
                priority SMALLINT NOT NULL DEFAULT 4,
                payload JSONB NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                generation INTEGER NOT NULL DEFAULT 1,
                attempts INTEGER NOT NULL DEFAULT 0,
                run_after TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                lease_until TIMESTAMPTZ,
                lease_token TEXT,
                last_error TEXT,
                result JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                finished_at TIMESTAMPTZ
            )
        ''')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS last_action TEXT')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS decided_by BIGINT')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS decided_at TIMESTAMPTZ')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS uploader_id BIGINT')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS warning_applied BOOLEAN NOT NULL DEFAULT FALSE')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS manual_hidden BOOLEAN NOT NULL DEFAULT FALSE')
        await conn.execute('ALTER TABLE report_cases ADD COLUMN IF NOT EXISTS card_is_text BOOLEAN NOT NULL DEFAULT FALSE')
        await conn.execute('''CREATE TABLE IF NOT EXISTS report_decisions (
            id BIGSERIAL PRIMARY KEY, message_id BIGINT NOT NULL, reason TEXT NOT NULL,
            approved BOOLEAN NOT NULL, actor BIGINT NOT NULL, previous_category TEXT,
            new_category TEXT, warning_added BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), reversed_at TIMESTAMPTZ, reversed_by BIGINT
        )''')
        await conn.execute("UPDATE report_cases SET manual_hidden = TRUE WHERE last_action = 'hide' AND NOT manual_hidden")
        await conn.execute('''UPDATE report_cases c SET uploader_id = m.uploader_id
            FROM media_hashes m WHERE c.message_id = m.message_id AND c.uploader_id IS NULL''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS takedown_requests (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                details TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                card_message_id BIGINT,
                decided_by BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS closed_upload_sessions (
                session_id TEXT PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('ALTER TABLE media_reports ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE')
        await conn.execute('ALTER TABLE media_reports ADD COLUMN IF NOT EXISTS refund_granted BOOLEAN NOT NULL DEFAULT FALSE')
        await conn.execute('ALTER TABLE media_reports ADD COLUMN IF NOT EXISTS decision TEXT')
        await conn.execute('ALTER TABLE background_jobs ADD COLUMN IF NOT EXISTS lease_token TEXT')
        await conn.execute('ALTER TABLE background_jobs ADD COLUMN IF NOT EXISTS result JSONB')
        await conn.execute('ALTER TABLE background_jobs ADD COLUMN IF NOT EXISTS priority SMALLINT NOT NULL DEFAULT 4')
        await conn.execute('''CREATE TABLE IF NOT EXISTS backup_state (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton), topic_id BIGINT,
            last_success_date DATE, last_success_at TIMESTAMPTZ, last_error TEXT,
            lease_token TEXT, lease_until TIMESTAMPTZ
        )''')
        await conn.execute('ALTER TABLE backup_state ADD COLUMN IF NOT EXISTS client_status TEXT')
        await conn.execute('INSERT INTO backup_state(singleton) VALUES(TRUE) ON CONFLICT DO NOTHING')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS upload_receipts (
                job_key TEXT PRIMARY KEY,
                result JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS fsm_storage (
                storage_key TEXT PRIMARY KEY,
                state TEXT,
                data JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('CREATE INDEX IF NOT EXISTS idx_background_jobs_ready_priority ON background_jobs (status, priority, run_after, id)')
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_background_jobs_expired_lease ON background_jobs (lease_until) WHERE status = 'running'")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_upload_jobs_session ON background_jobs ((payload->>'session'), (payload->>'user_id')) WHERE kind = 'upload'")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_upload_jobs_user_status ON background_jobs ((payload->>'user_id'), status) WHERE kind = 'upload'")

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
        ]:
            try:
                await conn.execute(col_query)
            except asyncpg.exceptions.DuplicateColumnError:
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
            except asyncpg.exceptions.DuplicateColumnError:
                pass

        await conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS points_balance BIGINT NOT NULL DEFAULT 0')
        await conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS points_credited_steps BIGINT NOT NULL DEFAULT 0')
        await conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS upload_limit_override INTEGER')
        await conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS vip_daily_bonus INTEGER NOT NULL DEFAULT 0')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY, value BIGINT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS app_migrations (
                migration_key TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        # Remove the retired five-report threshold once, preserving manual and sensitive holds.
        await conn.execute('''WITH applied AS (
                INSERT INTO app_migrations (migration_key) VALUES ('remove_five_report_hold_v1')
                ON CONFLICT DO NOTHING RETURNING 1
            ), restored AS (
                UPDATE media_hashes m SET is_available=TRUE FROM report_cases c
                WHERE c.message_id=m.message_id AND c.last_action='auto_hidden' AND NOT c.manual_hidden
                  AND EXISTS (SELECT 1 FROM applied)
                  AND NOT EXISTS (SELECT 1 FROM media_reports r WHERE r.message_id=c.message_id AND r.active AND r.reason='pedo')
                RETURNING m.message_id
            ), cases AS (
                UPDATE report_cases c SET status='restored',last_action='threshold_removed',updated_at=NOW()
                FROM restored r WHERE c.message_id=r.message_id RETURNING c.message_id
            )
            INSERT INTO background_jobs(job_key,kind,payload,priority)
            SELECT 'report:'||message_id::text,'report_card',jsonb_build_object('message_id',message_id),0 FROM cases
            ON CONFLICT(job_key) DO UPDATE SET generation=background_jobs.generation+1,
                status=CASE WHEN background_jobs.status='running' THEN 'running' ELSE 'pending' END,run_after=NOW(),attempts=0
        ''')
        await conn.execute('''INSERT INTO report_decisions(message_id,reason,approved,actor,created_at)
            SELECT c.message_id,split_part(c.last_action,'_',2),c.last_action LIKE 'approved_%',COALESCE(c.decided_by,0),COALESCE(c.decided_at,NOW())
            FROM report_cases c WHERE c.last_action IN ('approved_cat','rejected_cat','approved_spam','rejected_spam','approved_pedo','rejected_pedo')
            AND NOT EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id)
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS points_orders (
                id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, product TEXT NOT NULL,
                cost BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), completed_at TIMESTAMPTZ
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS admin_audit (
                id BIGSERIAL PRIMARY KEY, admin_id BIGINT NOT NULL, action TEXT NOT NULL,
                target TEXT, details TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        ''')
        from economy import DEFAULT_SETTINGS
        await conn.executemany('INSERT INTO app_settings (key, value) VALUES ($1, $2) ON CONFLICT DO NOTHING', list(DEFAULT_SETTINGS.items()))
        # Upgrade the original 700-point default once without overwriting custom prices.
        await conn.execute('''
            WITH applied AS (
                INSERT INTO app_migrations (migration_key) VALUES ('vip30_points_default_1500')
                ON CONFLICT DO NOTHING RETURNING 1
            )
            UPDATE app_settings SET value=1500, updated_at=NOW()
            WHERE key='points_vip_30' AND value=700 AND EXISTS (SELECT 1 FROM applied)
        ''')
        # Credit the recorded historical spend once; future restarts only credit any delta.
        await conn.execute('''
            UPDATE users SET points_balance = points_balance +
                ((GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100) - points_credited_steps) * 50,
                points_credited_steps = GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100
            WHERE (GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100) > points_credited_steps
        ''')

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
            except asyncpg.exceptions.DuplicateColumnError:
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
            
        await conn.execute('ALTER TABLE pending_media ADD COLUMN IF NOT EXISTS main_category TEXT;')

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
            'CREATE INDEX IF NOT EXISTS idx_takedown_user_id ON takedown_requests (user_id, id DESC);',
            'CREATE INDEX IF NOT EXISTS idx_media_reports_created ON media_reports (created_at);',
            'CREATE INDEX IF NOT EXISTS idx_upload_receipts_created ON upload_receipts (created_at);',
            'CREATE INDEX IF NOT EXISTS idx_processed_payments_created ON processed_payments (created_at);',
            'CREATE INDEX IF NOT EXISTS idx_user_seen_media_time ON user_seen_media (seen_at);',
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
                logger.exception("Veritabanı indeksi oluşturulamadı: %s", idx_query)
                raise

        logger.info("Veritabanı hazır!")
