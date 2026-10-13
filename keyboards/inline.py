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
    
    # 3. Satır: Günlük Ödül / Şans Çarkı
    builder.row(
        InlineKeyboardButton(text="🎁 Günlük Ödül", callback_data="menu_daily_claim"),
        InlineKeyboardButton(text="🎰 Şans Çarkı", callback_data="menu_wheel")
    )
    
    # 4. Satır: Mağaza / Referans
    builder.row(
        InlineKeyboardButton(text="💳 Mağaza", callback_data="store_main"),
        InlineKeyboardButton(text="👥 Referans", callback_data="menu_ref")
    )
    
    # 5. Satır: Destek (Bizimle İletişime Geç)
    builder.row(InlineKeyboardButton(text="🎧 Bizimle İletişime Geç", callback_data="menu_support"))
    
    # 6. Satır (Sadece Admin)
    if is_admin:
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
    builder.add(InlineKeyboardButton(text="🪙 Jeton Satın Al", callback_data="store_tokens"))
    builder.add(InlineKeyboardButton(text="👑 VIP Satın Al", callback_data="store_vip"))
    builder.add(InlineKeyboardButton(text="🎰 Çevirme Hakkı Satın Al", callback_data="store_spins"))
    builder.add(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    return builder.as_markup()

def get_store_spins_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🎰 1 Çevirme - 20 ⭐️", callback_data="buy_spin_1_20"))
    builder.add(InlineKeyboardButton(text="🎰 5 Çevirme - 90 ⭐️", callback_data="buy_spin_5_90"))
    builder.add(InlineKeyboardButton(text="🎰 10 Çevirme - 180 ⭐️", callback_data="buy_spin_10_180"))
    builder.add(InlineKeyboardButton(text="🎰 20 Çevirme - 340 ⭐️", callback_data="buy_spin_20_340"))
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

def get_store_packages_menu(media_type: str, main_cat: str):
    builder = InlineKeyboardBuilder()
    if media_type == "photo":
        builder.add(InlineKeyboardButton(text="10 Jeton - 30 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_10_30"))
        builder.add(InlineKeyboardButton(text="20 Jeton - 50 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_20_50"))
        builder.add(InlineKeyboardButton(text="30 Jeton - 70 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_30_70"))
        builder.add(InlineKeyboardButton(text="40 Jeton - 90 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_40_90"))
        builder.add(InlineKeyboardButton(text="50 Jeton - 100 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_50_100"))
    else:
        # Video jetonları x2 fiyat
        builder.add(InlineKeyboardButton(text="10 Jeton - 60 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_10_60"))
        builder.add(InlineKeyboardButton(text="20 Jeton - 100 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_20_100"))
        builder.add(InlineKeyboardButton(text="30 Jeton - 140 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_30_140"))
        builder.add(InlineKeyboardButton(text="40 Jeton - 180 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_40_180"))
        builder.add(InlineKeyboardButton(text="50 Jeton - 200 ⭐️", callback_data=f"buy_token_{main_cat}_{media_type}_50_200"))
        
    builder.add(InlineKeyboardButton(text="🔙 Geri", callback_data="store_tokens"))
    builder.adjust(1)
    return builder.as_markup()

def get_store_vip_menu():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👑 3 Günlük VIP - 250 ⭐️", callback_data="buy_vip_3_250"))
    builder.add(InlineKeyboardButton(text="👑 7 Günlük VIP - 500 ⭐️", callback_data="buy_vip_7_500"))
    builder.add(InlineKeyboardButton(text="👑 30 Günlük VIP - 1000 ⭐️", callback_data="buy_vip_30_1000"))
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

def get_vip_categories_download_menu(user_pulls: dict):
    """
    user_pulls: {category_name: {"photo": photo_pulls_int, "video": video_pulls_int}}
    Her VIP kategorisinden günde 3 Fotoğraf ve 3 Video çekilebilir.
    """
    builder = InlineKeyboardBuilder()
    cats = get_vip_categories()
    for cat in cats:
        p_used = user_pulls.get(cat, {}).get("photo", 0)
        v_used = user_pulls.get(cat, {}).get("video", 0)
        rem_p = max(0, 3 - p_used)
        rem_v = max(0, 3 - v_used)
        
        if rem_p > 0 or rem_v > 0:
            btn_text = f"👑 {cat} ({rem_p} 🖼️ | {rem_v} 🎥)"
            cb = f"vip_selcat_{cat}"
        else:
            btn_text = f"❌ {cat} (0/3 Doldu)"
            cb = f"vip_full_{cat}"
        builder.add(InlineKeyboardButton(text=btn_text, callback_data=cb))
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_vip_type_menu(category: str, rem_photo: int, rem_video: int):
    """
    Kullanıcıya seçtiği VIP kategorisinde Fotoğraf mı Video mu almak istediğini soran menü
    """
    builder = InlineKeyboardBuilder()
    if rem_photo > 0:
        builder.add(InlineKeyboardButton(text=f"🖼️ Fotoğraf Al ({rem_photo}/3)", callback_data=f"vip_dl_photo_{category}"))
    else:
        builder.add(InlineKeyboardButton(text="❌ Fotoğraf (0/3 Doldu)", callback_data="vip_typefull_photo"))
        
    if rem_video > 0:
        builder.add(InlineKeyboardButton(text=f"🎥 Video Al ({rem_video}/3)", callback_data=f"vip_dl_video_{category}"))
    else:
        builder.add(InlineKeyboardButton(text="❌ Video (0/3 Doldu)", callback_data="vip_typefull_video"))
        
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 Kategori Seçimine Dön", callback_data="menu_vip_download"))
    builder.row(InlineKeyboardButton(text="🏠 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

def get_vip_delivery_success_menu(category: str, rem_photo: int, rem_video: int):
    """
    VIP içerik teslim edildikten sonraki aksiyon menüsü
    """
    builder = InlineKeyboardBuilder()
    if rem_photo > 0:
        builder.add(InlineKeyboardButton(text=f"🖼️ Fotoğraf Al ({rem_photo}/3)", callback_data=f"vip_dl_photo_{category}"))
    if rem_video > 0:
        builder.add(InlineKeyboardButton(text=f"🎥 Video Al ({rem_video}/3)", callback_data=f"vip_dl_video_{category}"))
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="📂 Başka VIP Kategori Seç", callback_data="menu_vip_download"))
    builder.row(InlineKeyboardButton(text="🏠 Ana Menü", callback_data="menu_main"))
    return builder.as_markup()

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


