import uuid
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from asyncpg import Pool

from economy import POINT_PRODUCTS, get_setting

router = Router()


@router.callback_query(F.data == 'store_points')
async def points_menu(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT points_balance, total_stars_spent FROM users WHERE user_id=$1', call.from_user.id)
        if not user:
            return await call.answer('Kullanıcı bulunamadı.', show_alert=True)
        prices = {key: await get_setting(conn, value[0]) for key, value in POINT_PRODUCTS.items()}
    spent = max(0, user['total_stars_spent'] or 0)
    buttons = [[InlineKeyboardButton(text=f"{value[1]} — {prices[key]} puan", callback_data=f'pt_offer_{key}')]
               for key, value in POINT_PRODUCTS.items()]
    buttons.append([InlineKeyboardButton(text='🔙 Mağaza', callback_data='store_main')])
    await call.message.edit_text(
        f"🎁 <b>Puan Marketi</b>\n\nPuanın: <b>{user['points_balance']}</b>\n"
        f"⭐ Her 100 Stars harcamada 50 puan kazanırsın. Sonraki 50 puan için kalan: <b>{100 - spent % 100} Stars</b>\n\n"
        "Bir ödül seç:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data.startswith('pt_offer_'))
async def points_offer(call: CallbackQuery, db: Pool):
    key = call.data.removeprefix('pt_offer_')
    product = POINT_PRODUCTS.get(key)
    if not product:
        return await call.answer('Ürün bulunamadı.', show_alert=True)
    order_id = uuid.uuid4().hex
    async with db.acquire() as conn:
        cost = await get_setting(conn, product[0])
        await conn.execute('INSERT INTO points_orders (id,user_id,product,cost) VALUES ($1,$2,$3,$4)', order_id, call.from_user.id, key, cost)
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='✅ Onayla', callback_data=f'pt_buy_{order_id}')],
        [InlineKeyboardButton(text='🔙 Puan Marketi', callback_data='store_points')],
    ])
    await call.message.edit_text(f"🎁 <b>{product[1]}</b>\n\nFiyat: <b>{cost} puan</b>\nOnaylıyor musun?", reply_markup=markup, parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data.startswith('pt_buy_'))
async def points_buy(call: CallbackQuery, db: Pool):
    order_id = call.data.removeprefix('pt_buy_')
    if len(order_id) != 32 or any(c not in '0123456789abcdef' for c in order_id):
        return await call.answer('Geçersiz işlem.', show_alert=True)
    async with db.acquire() as conn:
        async with conn.transaction():
            order = await conn.fetchrow('SELECT * FROM points_orders WHERE id=$1 FOR UPDATE', order_id)
            if not order or order['user_id'] != call.from_user.id:
                return await call.answer('İşlem bulunamadı.', show_alert=True)
            if order['status'] != 'pending':
                return await call.answer('Bu işlem zaten tamamlandı.', show_alert=True)
            if await conn.fetchval("SELECT created_at < NOW() - INTERVAL '15 minutes' FROM points_orders WHERE id=$1", order_id):
                return await call.answer('Bu teklifin süresi doldu. Markete yeniden girin.', show_alert=True)
            product = POINT_PRODUCTS.get(order['product'])
            if not product:
                return await call.answer('Ürün bulunamadı.', show_alert=True)
            user = await conn.fetchrow('SELECT points_balance, vip_until FROM users WHERE user_id=$1 FOR UPDATE', call.from_user.id)
            if not user or user['points_balance'] < order['cost']:
                return await call.answer('Yeterli puanın yok.', show_alert=True)
            await conn.execute('UPDATE users SET points_balance=points_balance-$2 WHERE user_id=$1', call.from_user.id, order['cost'])
            kind, amount = product[2], product[3]
            if kind in ('photo', 'video'):
                column = 'nsfw_photo_tokens' if kind == 'photo' else 'nsfw_video_tokens'
                await conn.execute(f'UPDATE users SET {column}=COALESCE({column},0)+$2 WHERE user_id=$1', call.from_user.id, amount)
            else:
                now = datetime.now()
                active = user['vip_until'] and user['vip_until'] > now
                expires = (user['vip_until'] if active else now) + timedelta(days=amount)
                if active:
                    await conn.execute('UPDATE users SET vip_until=$2 WHERE user_id=$1', call.from_user.id, expires)
                else:
                    await conn.execute('''UPDATE users SET vip_until=$2, vip_started_at=$3,
                        vip_pulls_today=0, free_pulls_today=0, last_vip_pull_day=-1,
                        last_free_pull_day=-1, last_free_pull_date=NULL, last_vip_pull_date=NULL
                        WHERE user_id=$1''', call.from_user.id, expires, now)
                    await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id=$1', call.from_user.id)
            await conn.execute("UPDATE points_orders SET status='completed', completed_at=NOW() WHERE id=$1", order_id)
            await conn.execute('INSERT INTO transaction_logs (user_id,action_type,amount,description) VALUES ($1,$2,$3,$4)', call.from_user.id, 'SPEND_POINTS', order['cost'], product[1])
    await call.message.edit_text(f"✅ <b>{product[1]}</b> hesabına eklendi. {order['cost']} puan kullanıldı.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔙 Puan Marketi', callback_data='store_points')]]), parse_mode='HTML')
    await call.answer()
