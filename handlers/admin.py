from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from asyncpg import Pool
import config

router = Router()

def is_owner(message: Message) -> bool:
    return message.from_user.id == config.ADMIN_ID

async def is_mod_or_owner(message: Message, db: Pool) -> bool:
    if message.from_user.id == config.ADMIN_ID:
        return True
    async with db.acquire() as conn:
        is_mod = await conn.fetchval('SELECT is_mod FROM users WHERE user_id = $1', message.from_user.id)
        return bool(is_mod)

def extract_target_id(message: Message, args: list) -> int | None:
    if len(args) > 1 and args[1].isdigit():
        return int(args[1])
    if message.reply_to_message:
        text = message.reply_to_message.caption or message.reply_to_message.text
        if text:
            import re
            match = re.search(r"(?:ID|Yükleyen|Eden):\s*(\d+)", text)
            if match:
                return int(match.group(1))
        # Support grubu gibi yerlerde direkt mesaja yanıt verildiyse yollayanın ID'sini al
        if message.reply_to_message.from_user:
            return message.reply_to_message.from_user.id
    return None

@router.message(Command("admin_yardim", "admin"))
async def cmd_admin_help(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    
    is_admin = is_owner(message)
    
    help_text = (
        "🛠️ <b>YETKİLİ KOMUTLARI LİSTESİ</b>\n\n"
        "🔸 <b>Moderasyon & Kullanıcı İşlemleri</b>\n"
        "<code>/incele [ID]</code> - Kullanıcının tüm detaylı istatistiklerini (jeton, yükleme, son işlemler) gösterir.\n"
        "<code>/listele</code> - Sistemdeki en çok jetona, yıldıza sahip olanları ve VIP üyeleri listeler.\n"
        "<code>/ban [ID]</code> - Kullanıcıyı süresiz yasaklar.\n"
        "<code>/unban [ID]</code> - Kullanıcının yasağını açar ve uyarılarını sıfırlar.\n"
        "<code>/warn [ID]</code> - Kullanıcıya 1 uyarı verir. (3 uyarı = Otomatik Ban)\n"
        "<code>/unwarn [ID]</code> - Kullanıcının 1 uyarısını siler.\n"
    )
    
    if is_admin:
        help_text += (
            "<code>/mod [ID]</code> - Kullanıcıyı moderatör yapar.\n"
            "<code>/unmod [ID]</code> - Kullanıcının moderatörlüğünü alır.\n\n"
            "🔸 <b>Ödül & Satış İşlemleri (Sadece Admin)</b>\n"
            "<code>/jeton [ID] [photo|video|spin] [Miktar]</code> - Kullanıcıya jeton veya spin ekler.\n"
            "<code>/spin [ID] [Miktar]</code> - Kullanıcıya Şans Çarkı (spin) hakkı tanımlar.\n"
            "<code>/vip [ID] [Gün]</code> - Kullanıcıya VIP üyelik verir.\n"
            "<code>/unvip [ID]</code> - Kullanıcının VIP üyeliğini alır.\n"
            "<code>/createcode [Kod] [Sınır] [P] [V] [VIP]</code> - Promosyon kodu üretir.\n\n"
            "🔸 <b>Sistem & İstatistikler</b>\n"
            "<code>/stats</code> - Bot istatistiklerini gösterir.\n"
            "<code>/setup_topics</code> - Alt başlıkları oluşturur.\n"
        )
    
    await message.answer(help_text, parse_mode="HTML")

@router.message(Command("mod"))
async def cmd_mod(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /mod [Kullanıcı_ID]")
    
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET is_mod = TRUE WHERE user_id = $1', target_id)
    await message.answer(f"✅ {target_id} ID'li kullanıcı Moderatör yapıldı.")

@router.message(Command("unmod"))
async def cmd_unmod(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /unmod [Kullanıcı_ID]")
    
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET is_mod = FALSE WHERE user_id = $1', target_id)
    await message.answer(f"✅ {target_id} ID'li kullanıcının Moderatörlüğü alındı.")

@router.message(Command("jeton"))
async def cmd_jeton(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    
    rest_args = args[2:] if (len(args) > 1 and args[1].isdigit() and int(args[1]) == target_id) else args[1:]
    
    if not target_id or len(rest_args) < 2:
        return await message.answer("Kullanım: /jeton [Kullanıcı_ID] [photo|video|spin] [Miktar]\nÖrnek: /jeton 12345678 photo 10\nÖrnek: /jeton 12345678 spin 5")
    
    try:
        token_type = rest_args[0].lower()
        amount = int(rest_args[1])
    except ValueError:
        return await message.answer("Lütfen geçerli değerler girin.")
        
    if token_type not in ["photo", "video", "spin"]:
        return await message.answer("Tür 'photo', 'video' veya 'spin' olmalıdır.")
    
    if token_type == "spin":
        async with db.acquire() as conn:
            user = await conn.fetchrow('SELECT user_id FROM users WHERE user_id = $1', target_id)
            if not user:
                return await message.answer("Kullanıcı veritabanında bulunamadı.")
            await conn.execute('UPDATE users SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1 WHERE user_id = $2', amount, target_id)
            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', target_id, 'ADMIN_GRANT', amount, 'Admin tarafından spin hakkı tanımlandı')
        await message.answer(f"🎰 {target_id} ID'li kullanıcıya <b>+{amount} adet</b> Şans Çarkı (Spin) hakkı tanımlandı.", parse_mode="HTML")
        try:
            await message.bot.send_message(target_id, f"🎰 Yönetici tarafından hesabınıza <b>+{amount} adet Şans Çarkı çevirme hakkı</b> tanımlandı! Ana menüden Şans Çarkı'na girerek çarkı çevirebilirsiniz.", parse_mode="HTML")
        except Exception:
            pass
        return

    col = f"nsfw_{token_type}_tokens"
    async with db.acquire() as conn:
        try:
            user = await conn.fetchrow('SELECT user_id FROM users WHERE user_id = $1', target_id)
            if not user:
                return await message.answer("Kullanıcı veritabanında bulunamadı.")
            await conn.execute(f'UPDATE users SET {col} = {col} + $1 WHERE user_id = $2', amount, target_id)
            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', target_id, 'ADMIN_GRANT', amount, f'Admin tarafından {token_type} jetonu eklendi')
        except Exception as e:
            return await message.answer(f"Hata: {e}")
    
    await message.answer(f"✅ {target_id} ID'li kullanıcıya {amount} adet {token_type} jetonu verildi.")
    try:
        type_tr = "Fotoğraf" if token_type == "photo" else "Video"
        await message.bot.send_message(target_id, f"🎁 Yönetici tarafından hesabınıza <b>+{amount} adet {type_tr} Jetonu</b> tanımlandı!", parse_mode="HTML")
    except Exception:
        pass

@router.message(Command("spin"))
async def cmd_spin(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    
    rest_args = args[2:] if (len(args) > 1 and args[1].isdigit() and int(args[1]) == target_id) else args[1:]
    
    if not target_id or len(rest_args) < 1:
        return await message.answer("Kullanım: /spin [Kullanıcı_ID] [Miktar]\nÖrnek: /spin 12345678 5\n(Veya bir kullanıcının mesajına yanıt vererek: /spin 5)")
        
    try:
        amount = int(rest_args[0])
    except ValueError:
        return await message.answer("Miktar bir tam sayı olmalıdır.")
        
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT user_id FROM users WHERE user_id = $1', target_id)
        if not user:
            return await message.answer("Kullanıcı veritabanında bulunamadı.")
            
        await conn.execute('UPDATE users SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1 WHERE user_id = $2', amount, target_id)
        await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', target_id, 'ADMIN_GRANT', amount, 'Admin tarafından spin hakkı tanımlandı')
        
    await message.answer(f"🎰 {target_id} ID'li kullanıcıya <b>+{amount} adet</b> Şans Çarkı (Spin) hakkı tanımlandı.", parse_mode="HTML")
    try:
        await message.bot.send_message(target_id, f"🎰 Yönetici tarafından hesabınıza <b>+{amount} adet Şans Çarkı çevirme hakkı</b> tanımlandı! Ana menüden Şans Çarkı'na girerek çarkı çevirebilirsiniz.", parse_mode="HTML")
    except Exception:
        pass

@router.message(Command("vip"))
async def cmd_vip(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    
    rest_args = args[2:] if (len(args) > 1 and args[1].isdigit() and int(args[1]) == target_id) else args[1:]
    
    if not target_id or len(rest_args) < 1:
        return await message.answer("Kullanım: /vip [Kullanıcı_ID] [Gün_Sayısı]\nÖrnek: /vip 12345678 30")
    
    try:
        days = int(rest_args[0])
    except ValueError:
        return await message.answer("Lütfen geçerli sayılar girin.")
        
    from datetime import datetime, timedelta
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1', target_id)
        if not user:
            return await message.answer("Kullanıcı veritabanında bulunamadı.")
            
        current_vip = user['vip_until']
        now = datetime.now()
        
        if current_vip and current_vip > now:
            new_vip = current_vip + timedelta(days=days)
            vip_started = user['vip_started_at'] or now
        else:
            new_vip = now + timedelta(days=days)
            vip_started = now
            
        await conn.execute('''
            UPDATE users 
            SET vip_until = $1, 
                vip_started_at = $2, 
                vip_pulls_today = 0, 
                free_pulls_today = 0, 
                last_vip_pull_day = -1, 
                last_free_pull_day = -1,
                last_free_pull_date = NULL,
                last_vip_pull_date = NULL 
            WHERE user_id = $3
        ''', new_vip, vip_started, target_id)
        
        # Eski/kullanılmış VIP kategori çekim haklarını sıfırla
        await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id = $1', target_id)
        
    await message.answer(f"👑 {target_id} ID'li kullanıcıya {days} gün VIP tanımlandı ve hakları sıfırlandı.\nBitiş: {new_vip.strftime('%Y-%m-%d %H:%M')}")

@router.message(Command("unvip"))
async def cmd_unvip(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    
    if not target_id:
        return await message.answer("Kullanım: /unvip [Kullanıcı_ID]")
        
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1', target_id)
        if not user:
            return await message.answer("Kullanıcı veritabanında bulunamadı.")
            
        await conn.execute('''
            UPDATE users 
            SET vip_until = NULL, 
                vip_started_at = NULL,
                vip_pulls_today = 0,
                free_pulls_today = 0,
                last_vip_pull_day = -1,
                last_free_pull_day = -1,
                last_free_pull_date = NULL,
                last_vip_pull_date = NULL 
            WHERE user_id = $1
        ''', target_id)
        await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id = $1', target_id)
        
    await message.answer(f"👑 {target_id} ID'li kullanıcının VIP üyeliği iptal edildi.")

@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Pool):
    if not is_owner(message): return
    
    async with db.acquire() as conn:
        total_users = await conn.fetchval('SELECT COUNT(*) FROM users')
        vip_users = await conn.fetchval('SELECT COUNT(*) FROM users WHERE vip_until > NOW()')
        photo_count = await conn.fetchval("SELECT COUNT(*) FROM media_hashes WHERE media_type = 'photo' AND main_category = 'nsfw'")
        video_count = await conn.fetchval("SELECT COUNT(*) FROM media_hashes WHERE media_type = 'video' AND main_category = 'nsfw'")
        vip_media_count = await conn.fetchval('SELECT COUNT(*) FROM vip_media_hashes')
        total_stars = await conn.fetchval('SELECT SUM(total_stars_spent) FROM users')
        total_stars = total_stars if total_stars else 0
        
    stats_text = (
        "📊 <b>Bot İstatistikleri</b>\n\n"
        f"👥 Toplam Kullanıcı: <b>{total_users}</b>\n"
        f"👑 Aktif VIP Üye: <b>{vip_users}</b>\n\n"
        f"🖼️ Arşivdeki Fotoğraf: <b>{photo_count}</b>\n"
        f"🎥 Arşivdeki Video: <b>{video_count}</b>\n"
        f"💎 VIP Arşiv Medyası: <b>{vip_media_count}</b>\n\n"
        f"⭐️ Kazanılan Toplam Yıldız: <b>{total_stars}</b>"
    )
    
    await message.answer(stats_text, parse_mode="HTML")

@router.message(Command("createcode"))
async def cmd_createcode(message: Message, db: Pool):
    if not is_owner(message): return
    args = message.text.split()
    if len(args) < 6:
        return await message.answer("Kullanım: /createcode [Kod_Adı] [Kullanım_Sınırı] [Foto_Jeton] [Video_Jeton] [VIP_Gün]\nÖrnek: /createcode YUZKISI 100 5 5 0")
    
    code = args[1].upper()
    try:
        max_uses = int(args[2])
        photo = int(args[3])
        video = int(args[4])
        vip = int(args[5])
    except ValueError:
        return await message.answer("Lütfen sayısal değerleri doğru girin.")
        
    import asyncpg
    async with db.acquire() as conn:
        try:
            await conn.execute('''
                INSERT INTO promo_codes (code, max_uses, photo_reward, video_reward, vip_days)
                VALUES ($1, $2, $3, $4, $5)
            ''', code, max_uses, photo, video, vip)
            await message.answer(f"✅ Hediye Kodu Başarıyla Oluşturuldu!\n\n🎟️ Kod: <code>{code}</code>\n👥 Sınır: {max_uses} Kişi\n🎁 Ödüller: {photo} Foto, {video} Video, {vip} Gün VIP", parse_mode="HTML")
        except asyncpg.exceptions.UniqueViolationError:
            await message.answer("❌ Bu kod zaten mevcut.")

@router.message(Command("setup_topics"))
async def cmd_setup_topics(message: Message, db: Pool):
    if not is_owner(message): return
    await message.answer("⏳ Normal ve VIP kategoriler için Forum Konuları oluşturuluyor...")
    
    import asyncio
    from keyboards.inline import get_main_categories, get_vip_categories
    success = 0
    try:
        # 1. Normal Kategoriler
        mains = get_main_categories()
        for main_cat, data in mains.items():
            for sub_cat in data.get("sub_categories", []):
                async with db.acquire() as conn:
                    exists = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1 AND main_category = $2', sub_cat, main_cat)
                    if exists: continue
                
                topic = await message.bot.create_forum_topic(chat_id=config.CONTENT_GROUP_ID, name=sub_cat)
                async with db.acquire() as conn:
                    await conn.execute('''
                        INSERT INTO category_topics (category, main_category, thread_id)
                        VALUES ($1, $2, $3)
                    ''', sub_cat, main_cat, topic.message_thread_id)
                success += 1
                await asyncio.sleep(1.5)

        # 2. VIP Kategoriler
        vip_cats = get_vip_categories()
        for vip_cat in vip_cats:
            async with db.acquire() as conn:
                exists = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1 AND main_category = \'vip\'', vip_cat)
                if exists: continue

            topic = await message.bot.create_forum_topic(chat_id=config.CONTENT_GROUP_ID, name=f"👑 {vip_cat}")
            async with db.acquire() as conn:
                await conn.execute('''
                    INSERT INTO category_topics (category, main_category, thread_id)
                    VALUES ($1, $2, $3)
                ''', vip_cat, 'vip', topic.message_thread_id)
            success += 1
            await asyncio.sleep(1.5)
                
        await message.answer(f"✅ İşlem tamamlandı. {success} adet yeni kategori/VIP konusu oluşturuldu ve veritabanına kaydedildi.")
    except Exception as e:
        await message.answer(f"❌ Hata: {e}\n\n*Not: Arşiv grubunun (CONTENT_GROUP_ID) 'Konular (Topics)' özelliğinin açık olduğundan ve botun grupta Yönetici olduğundan emin olun!*")

@router.message(Command("ban"))
async def cmd_ban(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /ban [Kullanıcı_ID] [Sebep] veya mesaja yanıt verin.")
        
    reason = " ".join(args[2:]) if len(args) > 2 else "Belirtilmedi"
    
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', target_id)
        
    try:
        await message.bot.send_message(target_id, f"❌ <b>Hesabınız Yasaklandı!</b>\n\n<b>Sebep:</b> {reason}\n\nİtiraz etmek için /destek komutunu kullanabilirsiniz.", parse_mode="HTML")
    except:
        pass
        
    await message.answer(f"✅ {target_id} ID'li kullanıcı SÜRESİZ BANLANDI.\nSebep: {reason}")

@router.message(Command("unban"))
async def cmd_unban(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /unban [Kullanıcı_ID] veya mesaja yanıt verin.")
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET is_banned = FALSE, warnings = 0 WHERE user_id = $1', target_id)
        
    try:
        await message.bot.send_message(target_id, "✅ <b>Hesabınızın yasağı kaldırıldı.</b> Botu tekrar kullanabilirsiniz.", parse_mode="HTML")
    except:
        pass
        
    await message.answer(f"✅ {target_id} ID'li kullanıcının yasağı kaldırıldı ve uyarıları sıfırlandı.")

@router.message(Command("warn"))
async def cmd_warn(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /warn [Kullanıcı_ID] [Sebep] veya mesaja yanıt verin.")
        
    reason = " ".join(args[2:]) if len(args) > 2 else "Belirtilmedi"
    
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET warnings = warnings + 1 WHERE user_id = $1', target_id)
        warns = await conn.fetchval('SELECT warnings FROM users WHERE user_id = $1', target_id)
        if warns >= 3:
            await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', target_id)
            try:
                await message.bot.send_message(target_id, f"❌ <b>Hesabınız Yasaklandı!</b>\n\n<b>Uyarı Sebebi:</b> {reason}\n\nToplam 3/3 uyarıya ulaştığınız için hesabınız kalıcı olarak yasaklanmıştır. İtiraz için /destek kullanabilirsiniz.", parse_mode="HTML")
            except: pass
            await message.answer(f"⚠️ {target_id} ID'li kullanıcıya 1 uyarı eklendi. Toplam Uyarı: {warns}/3\n🚨 Kullanıcı 3 uyarı sınırını geçtiği için OTOMATİK BANLANDI!")
        else:
            try:
                await message.bot.send_message(target_id, f"⚠️ <b>Uyarı Aldınız! ({warns}/3)</b>\n\n<b>Sebep:</b> {reason}\n\nLütfen kurallara uyun. 3 uyarıya ulaştığınızda kalıcı olarak yasaklanacaksınız.", parse_mode="HTML")
            except: pass
            await message.answer(f"⚠️ {target_id} ID'li kullanıcıya 1 uyarı eklendi. Toplam Uyarı: {warns}/3")

@router.message(Command("unwarn"))
async def cmd_unwarn(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    if not target_id:
        return await message.answer("Kullanım: /unwarn [Kullanıcı_ID] veya mesaja yanıt verin.")
    async with db.acquire() as conn:
        await conn.execute('UPDATE users SET warnings = GREATEST(0, warnings - 1) WHERE user_id = $1', target_id)
        warns = await conn.fetchval('SELECT warnings FROM users WHERE user_id = $1', target_id)
    await message.answer(f"✅ {target_id} ID'li kullanıcının 1 uyarısı silindi. Mevcut Uyarı: {warns}/3")

@router.message(Command("listele"))
async def cmd_listele(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    
    status_msg = await message.answer("🔄 Veriler toplanıyor, lütfen bekleyin...")
    
    async with db.acquire() as conn:
        top_tokens = await conn.fetch('''
            SELECT u.user_id, u.first_name, u.username, 
                   (COALESCE(u.nsfw_photo_tokens, 0) + COALESCE(u.nsfw_video_tokens, 0)) as total_tokens,
                   COALESCE(u.referral_count, 0) as refs,
                   (SELECT COUNT(*) FROM media_hashes m WHERE m.uploader_id = u.user_id) as total_uploads
            FROM users u
            ORDER BY total_tokens DESC
            LIMIT 10
        ''')
        
        top_stars = await conn.fetch('''
            SELECT user_id, first_name, username, COALESCE(total_stars_spent, 0) as stars
            FROM users
            WHERE COALESCE(total_stars_spent, 0) > 0
            ORDER BY total_stars_spent DESC
            LIMIT 10
        ''')
        
        vips = await conn.fetch('''
            SELECT user_id, first_name, username, vip_until, COALESCE(referral_count, 0) as refs
            FROM users
            WHERE vip_until > NOW()
            ORDER BY vip_until DESC
        ''')
        
    text = "📊 <b>DETAYLI SİSTEM İSTATİSTİKLERİ</b> 📊\n\n"
    
    text += "💰 <b>EN ÇOK JETONU OLANLAR (TOP 10)</b>\n"
    if top_tokens:
        for i, r in enumerate(top_tokens, 1):
            name = r['first_name'] or "İsimsiz"
            username = f" (@{r['username']})" if r['username'] else ""
            text += f"{i}. {name}{username} | <code>{r['user_id']}</code> | <b>{r['total_tokens']} Jeton</b>\n"
    else:
        text += "Kayıt yok.\n"
        
    text += "\n⭐️ <b>EN ÇOK YILDIZ HARCAYANLAR (TOP 10)</b>\n"
    if top_stars:
        for i, r in enumerate(top_stars, 1):
            name = r['first_name'] or "İsimsiz"
            username = f" (@{r['username']})" if r['username'] else ""
            text += f"{i}. {name}{username} | <code>{r['user_id']}</code> | <b>{r['stars']} Yıldız</b>\n"
    else:
        text += "Kayıt yok.\n"
        
    text += f"\n👑 <b>AKTİF VIP ÜYELER ({len(vips)} Kişi)</b>\n"
    if vips:
        for i, r in enumerate(vips, 1):
            name = r['first_name'] or "İsimsiz"
            username = f" (@{r['username']})" if r['username'] else ""
            vip_date = r['vip_until'].strftime('%d.%m.%Y %H:%M')
            text += f"🔹 {name}{username} | <code>{r['user_id']}</code> | <b>{r['refs']} Ref</b> | Bitiş: {vip_date}\n"
    else:
        text += "Kayıt yok.\n"
        
    if len(text) > 4000:
        await status_msg.edit_text(text[:4000], parse_mode="HTML")
        await message.answer(text[4000:], parse_mode="HTML")
    else:
        await status_msg.edit_text(text, parse_mode="HTML")

@router.message(Command("incele"))
async def cmd_incele(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    args = message.text.split()
    target_id = extract_target_id(message, args)
    
    if not target_id:
        return await message.answer("Kullanım: /incele [Kullanıcı_ID] veya mesaja yanıt verin.")
        
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT * FROM users WHERE user_id = $1', target_id)
        if not user:
            return await message.answer("❌ Bu ID'ye sahip bir kullanıcı veritabanında bulunamadı.")
            
        uploads = await conn.fetchval('SELECT COUNT(*) FROM media_hashes WHERE uploader_id = $1', target_id)
        
    banned = "Evet ❌" if user['is_banned'] else "Hayır ✅"
    mod = "Evet 👮‍♂️" if user['is_mod'] else "Hayır"
    
    from datetime import datetime
    now = datetime.now()
    vip_status = "Yok"
    if user['vip_until'] and user['vip_until'] > now:
        vip_status = f"Var (Bitiş: {user['vip_until'].strftime('%d.%m.%Y %H:%M')})"
        
    text = (
        f"👤 <b>Kullanıcı İncelemesi</b>\n\n"
        f"<b>ID:</b> <code>{user['user_id']}</code>\n"
        f"<b>Adı:</b> {user['first_name']}\n"
        f"<b>Kullanıcı Adı:</b> @{user['username'] if user['username'] else 'Yok'}\n\n"
        f"<b>Banlı mı?:</b> {banned}\n"
        f"<b>Yetkili mi?:</b> {mod}\n"
        f"<b>Uyarı Sayısı:</b> {user['warnings']}/3\n"
        f"<b>VIP Durumu:</b> {vip_status}\n\n"
        f"<b>Jetonları:</b> {user['nsfw_photo_tokens']} Foto, {user['nsfw_video_tokens']} Video\n"
        f"<b>🎰 Çark (Spin) Hakkı:</b> {user['extra_wheel_spins'] or 0}\n"
        f"<b>Davet Ettiği Kişi:</b> {user['referral_count']}\n"
        f"<b>Toplam İçerik Yüklemesi:</b> {uploads}\n"
        f"<b>Güven Skoru:</b> {user['trust_score'] if user['trust_score'] is not None else 0}\n"
    )
    
    async with db.acquire() as conn:
        txs = await conn.fetch('''
            SELECT action_type, amount, description, created_at 
            FROM transaction_logs 
            WHERE user_id = $1 
            ORDER BY created_at DESC 
            LIMIT 5
        ''', target_id)
        
    tx_text = "\n\n<b>📜 Son 5 İşlem:</b>\n"
    if not txs:
        tx_text += "Kayıt yok."
    else:
        for t in txs:
            date_str = t['created_at'].strftime('%d.%m %H:%M')
            action = "🔴 Harcadı" if t['action_type'].startswith("SPEND") else "🟢 Kazandı"
            tx_text += f"• {date_str} | {action} <b>{t['amount']}</b> | {t['description']}\n"
            
    await message.answer(text + tx_text, parse_mode="HTML")

async def _run_broadcast(bot, status_msg: Message, users: list, announcement_text: str, db: Pool):
    import asyncio
    import time
    from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError
    
    total = len(users)
    success = 0
    failed = 0
    blocked_ids = []
    last_update_time = time.time()
    
    for i, u in enumerate(users, 1):
        uid = u['user_id']
        try:
            await bot.send_message(uid, announcement_text, parse_mode="HTML")
            success += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await bot.send_message(uid, announcement_text, parse_mode="HTML")
                success += 1
            except Exception:
                failed += 1
                blocked_ids.append(uid)
        except TelegramForbiddenError:
            failed += 1
            blocked_ids.append(uid)
        except Exception as e:
            err_msg = str(e).lower()
            if "blocked" in err_msg or "deactivated" in err_msg or "chat not found" in err_msg:
                blocked_ids.append(uid)
            failed += 1
            
        await asyncio.sleep(0.04)
        
        # Engellenen/aktif olmayan kullanıcıları toplu olarak veritabanında güncelle
        if len(blocked_ids) >= 20:
            try:
                async with db.acquire() as conn:
                    await conn.execute('UPDATE users SET is_active = FALSE WHERE user_id = ANY($1::bigint[])', blocked_ids)
                blocked_ids.clear()
            except Exception:
                pass
        
        current_time = time.time()
        if i % 25 == 0 or (current_time - last_update_time) > 4:
            percent = int((i / total) * 100) if total > 0 else 100
            try:
                await status_msg.edit_text(
                    f"📢 <b>Duyuru Gönderiliyor...</b>\n\n"
                    f"📊 <b>İlerleme:</b> %{percent} ({i}/{total})\n"
                    f"✅ Başarılı: {success}\n"
                    f"❌ Başarısız: {failed}",
                    parse_mode="HTML"
                )
                last_update_time = current_time
            except Exception:
                pass
                
    # Kalan engellenen kullanıcıları kaydet
    if blocked_ids:
        try:
            async with db.acquire() as conn:
                await conn.execute('UPDATE users SET is_active = FALSE WHERE user_id = ANY($1::bigint[])', blocked_ids)
        except Exception:
            pass

    try:
        await status_msg.edit_text(
            f"✅ <b>Duyuru Başarıyla Tamamlandı!</b>\n\n"
            f"👥 Gönderilen Aktif Kullanıcı: {total}\n"
            f"✅ Başarılı Gönderim: {success}\n"
            f"❌ Başarısız (Botu Engelleyenler/Hata): {failed}",
            parse_mode="HTML"
        )
    except Exception:
        pass

@router.message(Command("duyuru"))
async def cmd_duyuru(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db): return
    
    args = message.html_text.split(maxsplit=1)
    if len(args) < 2:
        return await message.answer("Kullanım: /duyuru [Mesajınız]\nHTML etiketleri kullanabilirsiniz.")
        
    announcement_text = args[1]
    import uuid
    broadcast_id = uuid.uuid4().hex
    async with db.acquire() as conn:
        result = await conn.execute('''
            INSERT INTO background_jobs (job_key, kind, payload)
            SELECT 'broadcast:' || $1 || ':' || user_id::text, 'broadcast',
                   jsonb_build_object('user_id', user_id, 'text', $2, 'broadcast_id', $1)
            FROM users WHERE is_active = TRUE AND is_banned = FALSE
            ON CONFLICT (job_key) DO NOTHING
        ''', broadcast_id, announcement_text)
    await message.answer(f"📢 Duyuru kuyruğa kaydedildi: {result.split()[-1]} kullanıcı. Durum: /duyuru_durum {broadcast_id}")

@router.message(Command("duyuru_durum"))
async def broadcast_status(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db):
        return
    args = message.text.split()
    if len(args) != 2 or len(args[1]) != 32 or any(c not in '0123456789abcdef' for c in args[1]):
        return await message.answer("Kullanım: /duyuru_durum [duyuru kimliği]")
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT status, COUNT(*) AS count FROM background_jobs WHERE job_key LIKE $1 GROUP BY status", f'broadcast:{args[1]}:%')
    counts = {row['status']: row['count'] for row in rows}
    await message.answer(f"📊 Duyuru: {args[1]}\nBekleyen: {counts.get('pending', 0)} | İşlenen: {counts.get('running', 0)} | Gönderilen: {counts.get('done', 0)} | Başarısız: {counts.get('failed', 0)}")

@router.message(Command("kuyruk_durum"))
async def queue_status(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db):
        return
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT kind, status, COUNT(*) AS count FROM background_jobs GROUP BY kind, status ORDER BY kind, status")
    if not rows:
        return await message.answer("Kuyruk boş.")
    lines = [f"{row['kind']} / {row['status']}: {row['count']}" for row in rows]
    await message.answer("Kuyruk durumu:\n" + "\n".join(lines))

@router.message(Command("kuyruk_hatalar"))
async def queue_errors(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db):
        return
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT id, kind, last_error FROM background_jobs WHERE status = 'failed' ORDER BY id DESC LIMIT 20")
    if not rows:
        return await message.answer("Başarısız kuyruk işi yok.")
    from html import escape
    lines = [f"<code>{r['id']}</code> {escape(r['kind'])}: {escape((r['last_error'] or '')[:160])}" for r in rows]
    await message.answer("Başarısız işler:\n" + "\n".join(lines), parse_mode="HTML")

@router.message(Command("kuyruk_tekrar"))
async def queue_retry(message: Message, db: Pool):
    if not await is_mod_or_owner(message, db):
        return
    args = message.text.split()
    if len(args) != 2 or not args[1].isdigit():
        return await message.answer("Kullanım: /kuyruk_tekrar [iş numarası]")
    async with db.acquire() as conn:
        changed = await conn.fetchval("UPDATE background_jobs SET status = 'pending', attempts = 0, run_after = NOW(), last_error = NULL WHERE id = $1 AND status = 'failed' RETURNING id", int(args[1]))
    await message.answer("İş tekrar sıraya alındı." if changed else "Başarısız iş bulunamadı.")

async def dashboard_text(db: Pool):
    async with db.acquire() as conn:
        row = await conn.fetchrow('''
            SELECT
              (SELECT COUNT(*) FROM upload_receipts WHERE created_at >= CURRENT_DATE AND result->>'status' = 'uploaded') AS uploads,
              (SELECT COUNT(*) FROM user_seen_media WHERE seen_at >= CURRENT_DATE) AS downloads,
              (SELECT COALESCE(SUM(amount), 0) FROM processed_payments WHERE created_at >= CURRENT_DATE) AS stars,
              (SELECT COUNT(*) FROM media_reports WHERE created_at >= CURRENT_DATE) AS reports,
              (SELECT COUNT(*) FROM takedown_requests WHERE status IN ('open','review')) AS takedowns,
              (SELECT COUNT(*) FROM background_jobs WHERE status='pending') AS pending,
              (SELECT COUNT(*) FROM background_jobs WHERE status='running') AS running,
              (SELECT COUNT(*) FROM background_jobs WHERE status='failed') AS failed,
              (SELECT COUNT(*) FROM users) AS users,
              (SELECT COUNT(*) FROM users WHERE vip_until > NOW()) AS vip
        ''')
    return ("📊 <b>Yönetici Paneli — Bugün</b>\n\n"
            f"📤 Yüklenen: <b>{row['uploads']}</b>\n"
            f"📥 Teslim edilen: <b>{row['downloads']}</b>\n"
            f"⭐ Bugün kaydedilen brüt ödeme: <b>{row['stars']} Yıldız</b>\n"
            f"🚨 Şikâyet: <b>{row['reports']}</b>\n"
            f"🗑 Açık kaldırma talebi: <b>{row['takedowns']}</b>\n\n"
            f"⏳ Kuyruk: {row['pending']} bekliyor · {row['running']} işleniyor · {row['failed']} hata\n"
            f"👥 Kullanıcı: {row['users']} · 👑 Aktif VIP: {row['vip']}\n\n"
            "<i>Ödeme, işlendiği gün sayılır; iadeler düşülmez. Yükleme ve ödeme sayıları yeni sistemin kayıtlarından hesaplanır.</i>")


def dashboard_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛠 Yönetim Merkezi", callback_data="am_home")],
        [InlineKeyboardButton(text="🔄 Yenile", callback_data="admin_dashboard")],
        [InlineKeyboardButton(text="🏠 Ana Menü", callback_data="menu_main")],
    ])

@router.message(Command("panel"))
async def admin_dashboard_command(message: Message, db: Pool):
    if not is_owner(message) or message.chat.type != 'private':
        return
    await message.answer(await dashboard_text(db), reply_markup=dashboard_keyboard(), parse_mode="HTML")

@router.callback_query(F.data == "admin_dashboard")
async def admin_dashboard_callback(call: CallbackQuery, db: Pool):
    if call.from_user.id != config.ADMIN_ID or not call.message or call.message.chat.type != 'private':
        return await call.answer("Bu panel yalnızca yöneticinin özel sohbetinde kullanılabilir.", show_alert=True)
    text = await dashboard_text(db)
    from aiogram.exceptions import TelegramBadRequest
    try:
        await call.message.edit_text(text, reply_markup=dashboard_keyboard(), parse_mode="HTML")
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            raise
    await call.answer()
