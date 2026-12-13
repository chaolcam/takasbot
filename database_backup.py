"""Daily complete PostgreSQL backup delivered to the configured archive forum."""
import asyncio
import logging
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit, unquote

from aiogram.types import FSInputFile
import config

logger = logging.getLogger(__name__)
# The requested Turkey time is explicitly UTC+03:00, independent of host timezone data.
ISTANBUL = timezone(timedelta(hours=3), 'TSİ')

def pg_environment(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ('postgres','postgresql') or not parsed.hostname or not parsed.username:
        raise ValueError('Geçersiz PostgreSQL bağlantısı')
    env = os.environ.copy()
    env.update(PGHOST=parsed.hostname,PGPORT=str(parsed.port or 5432),PGUSER=unquote(parsed.username),
               PGPASSWORD=unquote(parsed.password or ''),PGDATABASE=unquote(parsed.path.lstrip('/')),
               PGSSLMODE='require',PGCONNECT_TIMEOUT='20')
    return env

async def backup_once(bot, pool, now=None):
    now = now or datetime.now(ISTANBUL)
    if now.tzinfo is None: raise ValueError('Zaman dilimi gerekli')
    day = now.astimezone(ISTANBUL).date()
    token = uuid.uuid4().hex
    async with pool.acquire() as conn:
        state = await conn.fetchrow('''UPDATE backup_state SET lease_token=$1,lease_until=NOW()+INTERVAL '30 minutes'
            WHERE singleton AND (last_success_date IS NULL OR last_success_date<$2)
            AND (lease_until IS NULL OR lease_until<NOW()) RETURNING topic_id''',token,day)
    if not state: return False
    try:
        binary = os.environ.get('PG_DUMP_PATH') or shutil.which('pg_dump')
        if not binary: raise RuntimeError('pg_dump bulunamadı; yedek alınamadı')
        if not config.CONTENT_GROUP_ID: raise RuntimeError('Yedek grubu ayarlanmamış')
        with tempfile.TemporaryDirectory(prefix='takasbot-backup-') as directory:
            path = Path(directory) / f'takasbot-{day.isoformat()}.dump'
            proc = await asyncio.create_subprocess_exec(binary,'--format=custom','--no-owner','--no-acl',f'--file={path}',
                env=pg_environment(config.DB_URL),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.PIPE)
            try:
                _, stderr = await asyncio.wait_for(proc.communicate(),timeout=900)
            except asyncio.TimeoutError:
                proc.kill(); await proc.wait(); raise RuntimeError('Yedekleme zaman aşımına uğradı')
            except asyncio.CancelledError:
                proc.kill(); await proc.wait(); raise
            if proc.returncode:
                # pg_dump diagnostics can include connection information; never persist them verbatim.
                raise RuntimeError(f'pg_dump başarısız (çıkış kodu {proc.returncode})')
            if not path.is_file() or path.stat().st_size == 0: raise RuntimeError('Yedek dosyası boş')
            restore = str(Path(binary).with_name('pg_restore.exe' if os.name == 'nt' else 'pg_restore'))
            if not Path(restore).is_file(): raise RuntimeError('pg_restore bulunamadı; yedek doğrulanamadı')
            verify = await asyncio.create_subprocess_exec(restore,'--list',str(path),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            if await verify.wait() != 0: raise RuntimeError('Yedek arşivi doğrulanamadı')
            if path.stat().st_size > 49_000_000: raise RuntimeError('Yedek Telegram dosya sınırına yaklaşıyor; alternatif hedef gerekli')
            topic = state['topic_id']
            if not topic:
                created = await bot.create_forum_topic(chat_id=config.CONTENT_GROUP_ID,name='🗄 Veritabanı Yedekleri')
                topic = created.message_thread_id
                async with pool.acquire() as conn:
                    await conn.execute('UPDATE backup_state SET topic_id=$2 WHERE singleton AND lease_token=$1',token,topic)
            completed = datetime.now(ISTANBUL)
            delayed = ' · Gecikmeli' if completed.date() > day or completed.hour > 0 else ''
            await bot.send_document(chat_id=config.CONTENT_GROUP_ID,message_thread_id=topic,
                document=FSInputFile(path),caption=f'🗄 Tam veritabanı yedeği · {day:%d.%m.%Y} · Gönderim {completed:%H:%M} TSİ{delayed}',protect_content=False)
        async with pool.acquire() as conn:
            await conn.execute('''UPDATE backup_state SET last_success_date=$2,last_success_at=NOW(),last_error=NULL,
                lease_token=NULL,lease_until=NULL WHERE singleton AND lease_token=$1''',token,day)
        return True
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception('Veritabanı yedeği başarısız')
        async with pool.acquire() as conn:
            await conn.execute('''UPDATE backup_state SET last_error=$2,lease_token=NULL,lease_until=NOW()+INTERVAL '15 minutes'
                WHERE singleton AND lease_token=$1''',token,str(exc)[:300])
        return False

async def run_backup_worker(bot, pool):
    try:
        await check_toolchain(pool)
    except Exception:
        logger.exception('Yedek aracı kontrol edilemedi')
    while True:
        try:
            await backup_once(bot,pool)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Yedek görevi çalıştırılamadı')
        await asyncio.sleep(60)

async def check_toolchain(pool):
    """Publish whether this process has a client new enough for the server."""
    try:
        binary = os.environ.get('PG_DUMP_PATH') or shutil.which('pg_dump')
        if not binary: raise RuntimeError('pg_dump bulunamadı')
        proc = await asyncio.create_subprocess_exec(binary,'--version',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        import re
        match = re.search(r'(\d+)\.(\d+)',out.decode(errors='replace'))
        if proc.returncode or not match: raise RuntimeError('pg_dump sürümü okunamadı')
        client_major = int(match.group(1))
        async with pool.acquire() as conn:
            server_major = int(await conn.fetchval("SHOW server_version_num")) // 10000
        restore = Path(binary).with_name('pg_restore.exe' if os.name == 'nt' else 'pg_restore')
        if not restore.is_file(): raise RuntimeError('pg_restore bulunamadı')
        if client_major < server_major: raise RuntimeError(f'pg_dump {client_major}, sunucu {server_major}: uyumsuz')
        status = f'Uyumlu: pg_dump {client_major}, sunucu {server_major} · tüm şemalar · v3'
    except Exception as exc:
        status = f'HAZIR DEĞİL: {type(exc).__name__}: {exc}'[:300]
    async with pool.acquire() as conn:
        await conn.execute('UPDATE backup_state SET client_status=$1 WHERE singleton',status)
    logger.info('Yedek aracı: %s',status)
    return status
