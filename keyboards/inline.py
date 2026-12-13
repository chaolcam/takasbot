from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
import json
import os

def get_main_categories():
    try:
        with open("categories.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("main_categories", {})
    except Exception:
        return {}

def get_sub_categories(main_cat: str):
    mains = get_main_categories()
    if main_cat in mains:
        return mains[main_cat].get("sub_categories", [])
    return []

def get_all_sub_categories():
    mains = get_main_categories()
    subs = []
    for k, v in mains.items():
        subs.extend(v.get("sub_categories", []))
    return subs

def get_vip_categories():
    try:
        with open("categories.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("vip_categories", [])
    except Exception:
        return []

import config

def get_main_menu(user_id: int = 0, bot_username: str = ""):
    is_admin = (user_id == config.ADMIN_ID)
    builder = InlineKeyboardBuilder()
    
    # 1. Satır: İçerik Yükle / İçerik Al
    builder.row(
        InlineKeyboardButton(text="📤 İçerik Yükle", callback_data="menu_upload"),
        InlineKeyboardButton(text="📥 İçerik Al", callback_data="menu_download")
    )
    
    # 2. Satır: VIP İçerik Al
    builder.row(InlineKeyboardButton(text="👑 VIP İçerik Al", callback_data="menu_vip_download"))
    
    # Profil ve ödüller ayrıntılı ekranlarda gösterilir.
    builder.row(
        InlineKeyboardButton(text="👤 Profilim", callback_data="menu_profile"),
        InlineKeyboardButton(text="🛍 Market", callback_data="store_main")
    )
    
    # 4. Satır: Mağaza / Referans
    builder.row(
        InlineKeyboardButton(text="🎁 Ödüller", callback_data="menu_rewards"),
        InlineKeyboardButton(text="👥 Davet Et", callback_data="menu_ref")
    )
    
    # 5. Satır: Destek (Bizimle İletişime Geç)
    builder.row(InlineKeyboardButton(text="🎧 Bizimle İletişime Geç", callback_data="menu_support"))
    
    # 6. Satır (Sadece Admin)
    if is_admin:
        builder.row(InlineKeyboardButton(text="📊 Yönetici Paneli", callback_data="admin_dashboard"))
        builder.row(InlineKeyboardButton(text="👑 VIP Arşive Yükle", callback_data="admin_vip_upload"))
        
    return builder.as_markup()

def get_wheel_menu(extra_spins: int = 0):
    builder = InlineKeyboardBuilder()
    if extra_spins > 0:
        btn_text = f"🎰 Çarkı Çevir ({extra_spins} Hak)"
        builder.row(InlineKeyboardButton(text=btn_text, callback_data="wheel_spin"))
    else:
        builder.row(InlineKeyboardButton(text="❌ Çevirme Hakkı Yok", callback_data="wheel_no_spins"))
    builder.row(InlineKeyboardButton(text="🛒 Mağazadan Çevirme Hakkı Al", callback_data="wheel_buy_spin_stars"))
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_store_main_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🎁 Puan Marketi", callback_data="store_points"))
    builder.add(InlineKeyboardButton(text="🪙 Jeton Satın Al", callback_data="store_tokens"))
    builder.add(InlineKeyboardButton(text="👑 VIP Satın Al", callback_data="store_vip"))
    builder.add(InlineKeyboardButton(text="🎰 Çevirme Hakkı Satın Al", callback_data="store_spins"))
    builder.add(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_store_spins_menu(prices=None):
    from economy import DEFAULT_SETTINGS
    prices = prices or {n: DEFAULT_SETTINGS[f'stars_spin_{n}'] for n in (1,5,10,20)}
    builder = InlineKeyboardBuilder()
    for n in (1,5,10,20):
        builder.add(InlineKeyboardButton(text=f"🎰 {n} Çevirme - {prices[n]} ⭐️", callback_data=f"buy_spin_{n}_{prices[n]}"))
    builder.add(InlineKeyboardButton(text="🔙 Geri", callback_data="store_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_ref_menu(user_id: int, bot_username: str):
    builder = InlineKeyboardBuilder()
    import urllib.parse
    text = urllib.parse.quote("Ücretsiz içerik takas botunu hemen kullanmaya başla!")
    url = f"https://t.me/share/url?url=https://t.me/{bot_username}?start={user_id}&text={text}"
    builder.row(InlineKeyboardButton(text="📢 Davet Linkini Paylaş", url=url))
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_support_menu():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔓 Ban açtırma / Uyarı sildirme", callback_data="support_topic_ban"))
    builder.row(InlineKeyboardButton(text="🪙 Jeton Yüklenmedi", callback_data="support_topic_jeton"))
    builder.row(InlineKeyboardButton(text="👑 VIP Üyelik Sorunu", callback_data="support_topic_vip"))
    builder.row(InlineKeyboardButton(text="🐛 Botta Hata/Bug Var", callback_data="support_topic_bug"))
    builder.row(InlineKeyboardButton(text="🤝 Reklam ve İşbirliği", callback_data="support_topic_collab"))
    builder.row(InlineKeyboardButton(text="🗑️ İçerik Kaldırma Talebi", callback_data="support_remove"))
    builder.row(InlineKeyboardButton(text="📋 Kaldırma Taleplerim", callback_data="support_my_removals"))
    builder.row(InlineKeyboardButton(text="💬 Diğer (Yazarak Anlat)", callback_data="support_topic_other"))
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_store_tokens_menu(main_cat: str):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🖼️ Foto Jetonu Al", callback_data=f"store_photo_{main_cat}"))
    builder.add(InlineKeyboardButton(text="🎥 Video Jetonu Al", callback_data=f"store_video_{main_cat}"))
    builder.add(InlineKeyboardButton(text="🔙 Geri", callback_data="store_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_store_packages_menu(media_type: str, main_cat: str, prices=None):
    from economy import DEFAULT_SETTINGS
    prices = prices or {n: DEFAULT_SETTINGS[f'stars_{media_type}_{n}'] for n in (10,20,30,40,50)}
    builder = InlineKeyboardBuilder()
    for n in (10,20,30,40,50):
        builder.add(InlineKeyboardButton(text=f"{n} Jeton - {prices[n]} ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_{n}_{prices[n]}"))
    builder.add(InlineKeyboardButton(text="🔙 Geri", callback_data="store_tokens"))
    builder.adjust(1)
    return builder.as_markup()

def get_store_vip_menu(prices=None):
    from economy import DEFAULT_SETTINGS
    prices = prices or {n: DEFAULT_SETTINGS[f'stars_vip_{n}'] for n in (3,7,30)}
    builder = InlineKeyboardBuilder()
    for n in (3,7,30):
        builder.add(InlineKeyboardButton(text=f"👑 {n} Günlük VIP - {prices[n]} ⭐️", callback_data=f"buy_vip_{n}_{prices[n]}"))
    builder.add(InlineKeyboardButton(text="🔙 Geri", callback_data="store_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_download_type_menu(main_cat: str):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🖼️ Fotoğraf", callback_data=f"dltype_{main_cat}_photo"))
    builder.add(InlineKeyboardButton(text="🎥 Video", callback_data=f"dltype_{main_cat}_video"))
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 İptal / Geri", callback_data="menu_download"))
    return builder.as_markup()

def get_sub_categories_menu(main_cat: str, action: str, counts: dict = None):
    builder = InlineKeyboardBuilder()
    categories = get_sub_categories(main_cat)
    
    for cat in categories:
        text = cat
        if counts is not None:
            c = counts.get(cat, 0)
            text = f"{cat} ({c})"
        builder.add(InlineKeyboardButton(text=text, callback_data=f"cat_{action}_{cat}"))
        
    builder.adjust(2)
    
    # Geri butonu ana menüye gitmeli (ana kategori seçimi kalktı)
    builder.row(InlineKeyboardButton(text="🔙 Geri", callback_data="menu_main"))
    return builder.as_markup()

def get_cancel_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_finish_upload_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ İşlemi Tamamla (Ana Menü)", callback_data="menu_main"))
    return builder.as_markup()

def get_download_success_menu(category: str):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text=f"🔄 Tekrar {category} Al", callback_data=f"cat_download_{category}"))
    builder.add(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_report_menu(message_id: int, can_save_content: bool = True):
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="👍", callback_data=f"like_{message_id}"),
        InlineKeyboardButton(text="👎", callback_data=f"dislike_{message_id}")
    )
    builder.row(InlineKeyboardButton(text="⚠️ Şikayet Et", callback_data=f"report_{message_id}"))
    if not can_save_content:
        builder.row(InlineKeyboardButton(text="👑 VIP Ol (Kaydetmeyi Aç)", callback_data="buy_vip_from_media"))
    return builder.as_markup()

def get_report_reasons_menu(message_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🚨 Pedofili İçeriği", callback_data=f"rep_pedo_{message_id}"))
    builder.row(InlineKeyboardButton(text="❓ Kategori Alakasız", callback_data=f"rep_cat_{message_id}"))
    builder.row(InlineKeyboardButton(text="🗑️ Saçma İçerik", callback_data=f"rep_spam_{message_id}"))
    builder.row(InlineKeyboardButton(text="🔙 İptal", callback_data=f"cancel_rep_{message_id}"))
    return builder.as_markup()

def get_admin_report_menu(report_id: int, report_type: str):
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="✅ Doğru (Şikayeti Onayla)", callback_data=f"admrep_ok_{report_id}_{report_type}"))
    builder.row(InlineKeyboardButton(text="❌ Yanlış (Asılsız Şikayet)", callback_data=f"admrep_no_{report_id}_{report_type}"))
    builder.row(InlineKeyboardButton(text="🗑️ Arşivden Sil", callback_data=f"admrep_del_{report_id}_{report_type}"))
    return builder.as_markup()

def get_admin_report_category_menu(report_id: int):
    # This will be shown if they click "Doğru" on a Category Mismatch report
    builder = InlineKeyboardBuilder()
    mains = get_main_categories()
    categories = []
    if "nsfw" in mains:
        categories = mains["nsfw"].get("sub_categories", [])
    
    for cat in categories:
        builder.add(InlineKeyboardButton(text=cat, callback_data=f"admcat_{report_id}_{cat}"))
        
    builder.adjust(2)
    return builder.as_markup()

def get_approval_menu(pending_id: int):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Onayla", callback_data=f"app_{pending_id}"))
    builder.add(InlineKeyboardButton(text="❌ Reddet", callback_data=f"rej_{pending_id}"))
    builder.adjust(2)
    return builder.as_markup()

def get_album_approval_menu(group_id: str):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Albümü Onayla", callback_data=f"appg_{group_id}"))
    builder.add(InlineKeyboardButton(text="❌ Albümü Reddet", callback_data=f"rejg_{group_id}"))
    builder.adjust(2)
    return builder.as_markup()

def get_admin_delete_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🗑️ Arşivden Sil", callback_data="admin_delete_media"))
    return builder.as_markup()

def get_log_actions_menu(message_id: int, uploader_id: int, reporter_id: int):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Haklı (Sil & Ceza)", callback_data=f"modask_appr_{message_id}_{uploader_id}_{reporter_id}"))
    builder.add(InlineKeyboardButton(text="❌ Asılsız Şikayet", callback_data=f"modask_fake_{message_id}_{uploader_id}_{reporter_id}"))
    builder.add(InlineKeyboardButton(text="🔄 Kategori Değiştir", callback_data=f"modask_cat_{message_id}_{uploader_id}_{reporter_id}"))
    builder.adjust(1)
    return builder.as_markup()

def get_mod_confirm_menu(action: str, message_id: int, uploader_id: int, reporter_id: int):
    builder = InlineKeyboardBuilder()
    if action == "cat":
        # Kategoriler için direkt seçim ekranı + Geri dön
        categories = get_all_sub_categories()
        for cat in categories:
            builder.add(InlineKeyboardButton(text=cat, callback_data=f"setcat_{message_id}_{reporter_id}_{cat}"))
        builder.adjust(2)
        builder.row(InlineKeyboardButton(text="🔙 Geri Dön", callback_data=f"modback_{message_id}_{uploader_id}_{reporter_id}"))
    else:
        # Onay ekranı
        builder.add(InlineKeyboardButton(text="⚠️ ONAYLIYORUM", callback_data=f"moddo_{action}_{message_id}_{reporter_id}"))
        builder.add(InlineKeyboardButton(text="🔙 Geri Dön", callback_data=f"modback_{message_id}_{uploader_id}_{reporter_id}"))
        builder.adjust(1)
    return builder.as_markup()

def get_vip_categories_download_menu(remaining: int):
    builder = InlineKeyboardBuilder()
    for cat in get_vip_categories():
        builder.add(InlineKeyboardButton(text=f"👑 {cat}", callback_data=f"vip_selcat_{cat}"))
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_vip_type_menu(category: str, remaining: int):
    builder = InlineKeyboardBuilder()
    if remaining:
        builder.add(InlineKeyboardButton(text="🖼️ Fotoğraf Al", callback_data=f"vip_dl_photo_{category}"))
        builder.add(InlineKeyboardButton(text="🎥 Video Al", callback_data=f"vip_dl_video_{category}"))
        builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 Kategori Seçimine Dön", callback_data="menu_vip_download"))
    builder.row(InlineKeyboardButton(text="🏠 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_vip_delivery_success_menu(category: str, remaining: int):
    return get_vip_type_menu(category, remaining)

def get_vip_categories_upload_menu():
    """
    Admin için VIP kategori seçim menüsü
    """
    builder = InlineKeyboardBuilder()
    cats = get_vip_categories()
    for cat in cats:
        builder.add(InlineKeyboardButton(text=f"👑 {cat}", callback_data=f"vip_upcat_{cat}"))
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_vip_media_admin_menu(message_id: int):
    """
    VIP arşive kopyalanan mesajların altına eklenen admin silme butonu
    """
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🗑️ VIP Arşivden Sil", callback_data=f"vip_del_{message_id}"))
    return builder.as_markup()


