from aiogram import Router, F, BaseMiddleware
from background_jobs import enqueue
from aiogram.types import CallbackQuery
from asyncpg import Pool
import config
import re
import logging
import uuid

from keyboards.inline import (
    get_report_reasons_menu, 
    get_report_menu, 
    get_admin_report_menu, 
    get_admin_report_category_menu, 
    get_admin_delete_menu
)
from handlers.upload import award_media_tokens

logger = logging.getLogger(__name__)

router = Router()

class ModeratorGuard(BaseMiddleware):
    async def __call__(self, handler, event, data):
        action = event.data or ""
        if action.startswith("case_") and (not event.message or event.message.chat.id != config.LOG_CHANNEL_ID):
            return await event.answer("Bu işlem yalnızca yönetici kanalında kullanılabilir.", show_alert=True)
        if action == "admin_delete_media" and (not event.message or event.message.chat.id != config.CONTENT_GROUP_ID):
            return await event.answer("Bu işlem yalnızca içerik arşivinde kullanılabilir.", show_alert=True)
        protected = ("admrep_", "admcat_", "admin_delete_media", "app_", "rej_", "appg_", "rejg_", "case_")
        if action.startswith(protected) and event.from_user.id != config.ADMIN_ID:
            async with data["db"].acquire() as conn:
                is_mod = await conn.fetchval("SELECT is_mod FROM users WHERE user_id = $1", event.from_user.id)
            if not is_mod:
                return await event.answer("Bu işlem yalnızca yöneticiler içindir.", show_alert=True)
        return await handler(event, data)

router.callback_query.outer_middleware(ModeratorGuard())

# --- ŞİKAYET ET (REPORT) AŞAMA 1 ---
@router.callback_query(F.data.startswith("report_"))
async def start_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[1])
    await call.message.edit_caption(
        caption="⚠️ <b>İçerik Şikâyeti</b>\n\nLütfen bir sebep seçin. Aynı içerik için tek bir aktif şikâyet sayılır.",
        reply_markup=get_report_reasons_menu(reported_msg_id),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("cancel_rep_"))
async def cancel_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[2])
    await call.message.edit_caption(caption="\u200b", reply_markup=get_report_menu(reported_msg_id))

# --- ŞİKAYET ET AŞAMA 2 (SEBEP SEÇİMİ) ---
@router.callback_query(F.data.startswith("rep_"))
async def handle_report_reason(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 3 or parts[1] not in ("pedo", "cat", "spam") or not parts[2].isdigit():
        return await call.answer("Geçersiz şikâyet.", show_alert=True)
    reason, message_id, user_id = parts[1], int(parts[2]), call.from_user.id
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT message_id, is_available, uploader_id FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik artık arşivde bulunmuyor.", show_alert=True)
            seen = await conn.fetchval('SELECT 1 FROM user_seen_media WHERE user_id = $1 AND message_id = $2', user_id, message_id)
            if not seen:
                return await call.answer("Yalnızca size gönderilen içeriği şikâyet edebilirsiniz.", show_alert=True)
            await conn.execute("INSERT INTO report_cases (message_id, uploader_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", message_id, media['uploader_id'])
            inserted = await conn.fetchval('''
                INSERT INTO media_reports (message_id, user_id, reason, active)
                VALUES ($1, $2, $3, TRUE)
                ON CONFLICT (message_id, user_id) DO UPDATE SET reason = EXCLUDED.reason,
                    active = TRUE, created_at = NOW() WHERE NOT media_reports.active
                RETURNING user_id
            ''', message_id, user_id, reason)
            if not inserted:
                return await call.answer("Bu içerik için şikâyetiniz zaten kayıtlı.", show_alert=True)
            count = await conn.fetchval('SELECT COUNT(*) FROM media_reports WHERE message_id = $1 AND active', message_id)
            if count >= 5:
                if media['is_available'] and media['uploader_id']:
                    await enqueue(conn, f'report-notify:{message_id}', 'user_notice', {
                        'user_id': media['uploader_id'],
                        'text': 'Yüklediğiniz bir içeriğin gönderimi, 5 farklı şikâyet sonrasında geçici olarak durduruldu. Yönetici inceleyebilir.'
                    })
                await conn.execute('UPDATE media_hashes SET is_available = FALSE WHERE message_id = $1', message_id)
                await conn.execute("UPDATE report_cases SET status = 'hidden', last_action = 'auto_hidden', decided_by = NULL, decided_at = NOW(), updated_at = NOW() WHERE message_id = $1", message_id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer("Şikâyetiniz kaydedildi. Teşekkürler.", show_alert=True)
    try:
        await call.message.delete()
    except Exception:
        logger.warning("Şikâyet eden kullanıcının medya mesajı silinemedi", exc_info=True)


@router.callback_query(F.data.startswith("case_"))
async def process_report_case(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 3 or parts[1] not in ("hide", "restore", "delete", "preview", "warn", "unwarn", "ban", "unban") or not parts[2].isdigit():
        return await call.answer("Geçersiz işlem.", show_alert=True)
    action, message_id = parts[1], int(parts[2])
    if action in ('warn', 'unwarn', 'ban', 'unban'):
        return await moderate_case_user(call, db, message_id, action)
    if action == 'preview':
        try:
            await call.bot.copy_message(chat_id=call.message.chat.id, from_chat_id=config.CONTENT_GROUP_ID, message_id=message_id, protect_content=False)
        except Exception:
            return await call.answer("Arşivdeki içerik gösterilemedi.", show_alert=True)
        return await call.answer()
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT file_hash FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik arşivde bulunmuyor.", show_alert=True)
            if action == 'delete':
                await conn.execute("INSERT INTO blocked_media_hashes (file_hash, reason) VALUES ($1, 'moderator') ON CONFLICT DO NOTHING", media['file_hash'])
                await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
                await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})
                status = 'deleted'
            elif action == 'restore':
                await conn.execute('UPDATE media_reports SET active = FALSE WHERE message_id = $1', message_id)
                await conn.execute('UPDATE media_hashes SET is_available = TRUE WHERE message_id = $1', message_id)
                status = 'restored'
            else:
                await conn.execute('UPDATE media_hashes SET is_available = FALSE WHERE message_id = $1', message_id)
                status = 'hidden'
            await conn.execute('UPDATE report_cases SET status = $2, last_action = $3, decided_by = $4, decided_at = NOW(), updated_at = NOW() WHERE message_id = $1', message_id, status, action, call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer("İşlem kaydedildi.", show_alert=True)


async def moderate_case_user(call, db, message_id, action):
    async with db.acquire() as conn:
        async with conn.transaction():
            case = await conn.fetchrow('SELECT uploader_id, warning_applied FROM report_cases WHERE message_id = $1 FOR UPDATE', message_id)
            if not case or not case['uploader_id']:
                return await call.answer('İçeriği yükleyen kullanıcı bulunamadı.', show_alert=True)
            user_id = case['uploader_id']
            if user_id == config.ADMIN_ID:
                return await call.answer('Bot sahibine bu işlem uygulanamaz.', show_alert=True)
            user = await conn.fetchrow('SELECT warnings, is_banned FROM users WHERE user_id = $1 FOR UPDATE', user_id)
            if not user:
                return await call.answer('Kullanıcı bulunamadı.', show_alert=True)
            warnings = user['warnings'] or 0
            banned = bool(user['is_banned'])
            if action == 'warn':
                if case['warning_applied']:
                    return await call.answer('Bu şikâyetten zaten uyarı verilmiş.', show_alert=True)
                warnings += 1
                banned = banned or warnings >= 3
                await conn.execute('UPDATE report_cases SET warning_applied = TRUE WHERE message_id = $1', message_id)
                notice = f'⚠️ Şikâyet edilen içeriğiniz nedeniyle uyarı aldınız. Uyarı sayınız: {warnings}/3.'
                if banned:
                    notice += ' Hesabınız yasaklandı.'
            elif action == 'unwarn':
                if not case['warning_applied']:
                    return await call.answer('Bu şikâyete ait kaldırılacak uyarı yok.', show_alert=True)
                warnings = max(0, warnings - 1)
                await conn.execute('UPDATE report_cases SET warning_applied = FALSE WHERE message_id = $1', message_id)
                notice = f'✅ Şikâyete bağlı bir uyarınız kaldırıldı. Uyarı sayınız: {warnings}/3.'
            elif action == 'ban':
                if banned:
                    return await call.answer('Kullanıcı zaten yasaklı.', show_alert=True)
                banned = True
                notice = '🚫 Şikâyet edilen içeriğiniz nedeniyle hesabınız yasaklandı.'
            else:
                if not banned:
                    return await call.answer('Kullanıcı zaten yasaklı değil.', show_alert=True)
                banned = False
                notice = '✅ Hesabınızın yasağı kaldırıldı.'
            await conn.execute('UPDATE users SET warnings = $2, is_banned = $3 WHERE user_id = $1', user_id, warnings, banned)
            await enqueue(conn, f'case-notice:{message_id}:{uuid.uuid4().hex}', 'user_notice', {'user_id': user_id, 'text': notice})
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer('İşlem kaydedildi. Kullanıcıya bildirim sıraya alındı.', show_alert=True)

# --- MODERATÖR AKSİYONLARI ---
@router.callback_query(F.data.startswith("admrep_"))
async def mod_process_report(call: CallbackQuery, db: Pool):
    data_parts = call.data.split("_")
    action = data_parts[1]
    message_id = int(data_parts[2])
    reason_code = data_parts[3]
    
    caption = call.message.caption
    uploader_id = None
    reporter_id = None
    
    u_match = re.search(r"Yükleyen:\s+(\d+)", caption)
    r_match = re.search(r"Şikayet Eden:\s+(\d+)", caption)
    
    if u_match: uploader_id = int(u_match.group(1))
    if r_match: reporter_id = int(r_match.group(1))
    
    if not uploader_id or not reporter_id:
        return await call.answer("Kullanıcı kimlikleri bulunamadı!")
        
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT media_type, main_category FROM media_hashes WHERE message_id = $1', message_id)
        if not media and action != "no":
            return await call.answer("İçerik arşivde yok!", show_alert=True)
            
        token_col = f"{media['main_category']}_photo_tokens" if media and media['media_type'] == "photo" else f"{media['main_category']}_video_tokens" if media else "nsfw_photo_tokens"
        cost = 1
            
        if action == "del":
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
            await conn.execute(f'UPDATE users SET {token_col} = GREATEST(0, COALESCE({token_col}, 0) - 1) WHERE user_id = $1', uploader_id)
            await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
            await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})
            
            try: await call.bot.send_message(reporter_id, "✅ <b>Şikayetiniz Sonuçlandı:</b>\nŞikayet ettiğiniz içerik kurallara aykırı (çöp/spam) bulunduğu için silindi ve harcadığınız jeton iade edildi.", parse_mode="HTML")
            except Exception: pass
            
            await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> İçerik arşivden tamamen silindi. Yükleyenden jeton kesildi, şikayetçiye jeton iade edildi.", parse_mode="HTML")
            return
            
        if reason_code == "pedo":
            if action == "ok":
                await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', uploader_id)
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
                await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
                await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})
                try: await call.bot.send_message(uploader_id, "🚨 <b>HESABINIZ YASAKLANDI!</b>\nÇocuk istismarı/Pedofili içeriği paylaştığınız için sistemden kalıcı olarak uzaklaştırıldınız.", parse_mode="HTML")
                except Exception: pass
                try: await call.bot.send_message(reporter_id, "✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Pedofili' şikayeti haklı bulundu. Kullanıcı kalıcı olarak banlandı ve jetonunuz iade edildi.", parse_mode="HTML")
                except Exception: pass
                await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, içerik silindi, yükleyen banlandı, jeton iade edildi.", parse_mode="HTML")
            else:
                await conn.execute(f'UPDATE users SET {token_col} = GREATEST(0, {token_col} - 2) WHERE user_id = $1', reporter_id)
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Pedofili' şikayeti <b>ASILSIZ</b> bulundu. Ağır bir kuralı asılsız yere suistimal ettiğiniz için hesabınızdan 2 ceza jetonu kesildi.", parse_mode="HTML")
                except Exception: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi, şikayetçiye 2 jeton ceza verildi.", parse_mode="HTML")
                
        elif reason_code == "cat":
            if action == "ok":
                await call.message.edit_reply_markup(reply_markup=get_admin_report_category_menu(message_id))
                return
            else:
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Alakasız Kategori' şikayeti <b>ASILSIZ</b> bulundu. Şikayet için harcadığınız jeton yandı.", parse_mode="HTML")
                except Exception: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi (Şikayetçinin jetonu yandı).", parse_mode="HTML")

        elif reason_code == "spam":
            if action == "ok":
                await conn.execute('UPDATE users SET warnings = warnings + 1 WHERE user_id = $1', uploader_id)
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
                await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
                await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})
                try: await call.bot.send_message(uploader_id, "⚠️ <b>UYARI!</b>\nYüklediğiniz bir içerik 'Saçma/Kalitesiz' bulunduğu için silindi ve sicilinize 1 uyarı işlendi.", parse_mode="HTML")
                except Exception: pass
                try: await call.bot.send_message(reporter_id, "✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Saçma İçerik' şikayeti haklı bulundu. İçerik silindi, yükleyene uyarı verildi ve jetonunuz iade edildi.", parse_mode="HTML")
                except Exception: pass
                await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, içerik silindi, yükleyene uyarı, şikayetçiye jeton iade.", parse_mode="HTML")
            else:
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Saçma İçerik' şikayeti <b>ASILSIZ</b> bulundu. Şikayet için harcadığınız jeton yandı.", parse_mode="HTML")
                except Exception: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi (Şikayetçinin jetonu yandı).", parse_mode="HTML")

        for u_id in [uploader_id, reporter_id]:
            warns = await conn.fetchval('SELECT warnings FROM users WHERE user_id = $1', u_id)
            if warns and warns >= 3:
                await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', u_id)
                try: await call.bot.send_message(u_id, "🚨 <b>HESABINIZ YASAKLANDI!</b>\n3 uyarı sınırına ulaştığınız için sistemden uzaklaştırıldınız.", parse_mode="HTML")
                except Exception: pass
                
@router.callback_query(F.data.startswith("admcat_"))
async def mod_category_change(call: CallbackQuery, db: Pool):
    data_parts = call.data.split("_")
    message_id = int(data_parts[1])
    new_cat = data_parts[2]
    
    caption = call.message.caption
    uploader_id = None
    reporter_id = None
    
    u_match = re.search(r"Yükleyen:\s+(\d+)", caption)
    r_match = re.search(r"Şikayet Eden:\s+(\d+)", caption)
    if u_match: uploader_id = int(u_match.group(1))
    if r_match: reporter_id = int(r_match.group(1))
    
    if not uploader_id or not reporter_id:
        return await call.answer("Kullanıcı kimlikleri bulunamadı!")
        
    async with db.acquire() as conn:
        await conn.execute('UPDATE media_hashes SET category = $1 WHERE message_id = $2', new_cat, message_id)
        media = await conn.fetchrow('SELECT media_type, main_category FROM media_hashes WHERE message_id = $1', message_id)
        if media:
            main_cat = media['main_category']
            token_col = f"{main_cat}_photo_tokens" if media['media_type'] == "photo" else f"{main_cat}_video_tokens"
            cost = 1
            
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
            
            try: await call.bot.send_message(reporter_id, f"✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Alakasız Kategori' şikayeti haklı bulundu. İçeriğin kategorisi <b>{new_cat}</b> olarak düzeltildi ve jetonunuz iade edildi.", parse_mode="HTML")
            except Exception: pass
            
            try: await call.bot.send_message(uploader_id, f"ℹ️ <b>BİLGİLENDİRME:</b>\nYüklediğiniz bir içerik yanlış kategoride olduğu için <b>{new_cat}</b> kategorisine taşındı.", parse_mode="HTML")
            except Exception: pass
                
    try:
        await call.bot.edit_message_caption(
            chat_id=config.CONTENT_GROUP_ID,
            message_id=message_id,
            caption=f"Kategori: {new_cat}\nGönderen ID: <code>{uploader_id}</code>",
            parse_mode="HTML",
            reply_markup=get_admin_delete_menu()
        )
    except Exception:
        pass
    
    await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, kategori <b>{new_cat}</b> yapıldı. Yükleyici bilgilendirildi, şikayetçiye jeton iade.", parse_mode="HTML")

# --- ADMİN: ARŞİVDEN VE DB'DEN SİLME ---
@router.callback_query(F.data == "admin_delete_media")
async def admin_delete_media(call: CallbackQuery, db: Pool):
    message_id = call.message.message_id
    
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT uploader_id, media_type, main_category FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik zaten silinmiş.", show_alert=True)
            if media:
                uploader_id = media['uploader_id']
                media_type = media['media_type'] or "photo"
                main_cat = media['main_category'] or "nsfw"
            
                token_col = f"{main_cat}_{media_type}_tokens"
                await conn.execute(f'UPDATE users SET {token_col} = GREATEST(0, COALESCE({token_col}, 0) - 1) WHERE user_id = $1', uploader_id)
            
            await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
            await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})

    await call.answer("✅ İçerik gönderimden kaldırıldı; arşivden silme sıraya alındı.", show_alert=True)

# --- ADMİN ONAY İŞLEMLERİ (ÖN ONAY SİSTEMİ) ---
@router.callback_query(F.data.startswith("app_"))
async def approve_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            await call.answer("Bu içerik zaten işlenmiş!", show_alert=True)
            return
            
        try:
            sent_msg = await call.bot.copy_message(
                chat_id=config.CONTENT_GROUP_ID,
                from_chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                caption=f"Kategori: {media['category']}\nGönderen ID: <code>{media['uploader_id']}</code>\n🛡️ Onaylandı",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
            
            await conn.execute('''
                INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
            ''', media['file_hash'], media['uploader_id'], sent_msg.message_id, media['category'], media['main_category'], media['phash'], media['media_type'])
            
            main_cat = media['main_category']
            photo_count = 1 if media['media_type'] == 'photo' else 0
            video_count = 1 if media['media_type'] == 'video' else 0
            
            p_earned, v_earned = await award_media_tokens(conn, media['uploader_id'], main_cat, media['category'], photo_count, video_count)
            await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', media['uploader_id'])
            await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
            
            if p_earned > 0 or v_earned > 0:
                reward_text = []
                if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
                if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
                try:
                    await call.bot.send_message(media['uploader_id'], f"🎉 <b>{media['category']}</b> kategorisine gönderdiğiniz içerik ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
                except Exception: pass
            
            await call.message.edit_caption(caption=f"✅ İçerik ONAYLANDI ve arşive eklendi.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")
        except Exception as e:
            logger.error(f"Onaylama hatasi: {e}")

@router.callback_query(F.data.startswith("rej_"))
async def reject_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            try: await call.message.delete()
            except Exception: pass
            return
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', media['uploader_id'])
        await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
        
        try:
            await call.bot.send_message(media['uploader_id'], f"❌ <b>{media['category']}</b> kategorisine gönderdiğiniz içerik REDDEDİLDİ!", parse_mode="HTML")
        except Exception: pass
        
        await call.message.edit_caption(caption=f"❌ İçerik REDDEDİLDİ.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("appg_"))
async def approve_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            await call.answer("Bu albüm zaten işlenmiş!", show_alert=True)
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
        count = len(medias)
        photo_count = sum(1 for m in medias if m['media_type'] == 'photo')
        video_count = sum(1 for m in medias if m['media_type'] == 'video')
        
        for media in medias:
            try:
                if media['media_type'] == 'photo':
                    sent_msg = await call.bot.send_photo(chat_id=config.CONTENT_GROUP_ID, photo=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu(), protect_content=False)
                else:
                    sent_msg = await call.bot.send_video(chat_id=config.CONTENT_GROUP_ID, video=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu(), protect_content=False)
                    
                await conn.execute('INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type) VALUES ($1, $2, $3, $4, $5, $6, $7)', media['file_hash'], uploader_id, sent_msg.message_id, category, media['main_category'], media['phash'], media['media_type'])
            except Exception as e:
                logger.error(f"Album send error: {e}")
                
        main_cat = medias[0]['main_category']
        p_earned, v_earned = await award_media_tokens(conn, uploader_id, main_cat, category, photo_count, video_count)
        
        await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        if p_earned > 0 or v_earned > 0:
            reward_text = []
            if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
            if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
            try:
                await call.bot.send_message(uploader_id, f"🎉 <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
            except Exception: pass
        else:
            try:
                await call.bot.send_message(uploader_id, f"✅ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI!", parse_mode="HTML")
            except Exception: pass
        
        await call.message.edit_text(text=f"✅ Albüm ONAYLANDI ve arşive eklendi ({count} medya).\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("rejg_"))
async def reject_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            try: await call.message.delete()
            except Exception: pass
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        try:
            await call.bot.send_message(uploader_id, f"❌ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM REDDEDİLDİ!", parse_mode="HTML")
        except Exception: pass
        
        await call.message.edit_text(text=f"❌ Albüm REDDEDİLDİ.\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")
