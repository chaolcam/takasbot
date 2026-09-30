import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
DB_URL = os.getenv("DB_URL")
CONTENT_GROUP_ID = int(os.getenv("CONTENT_GROUP_ID", 0)) if os.getenv("CONTENT_GROUP_ID") else 0
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", 0)) if os.getenv("LOG_CHANNEL_ID") else 0
SUPPORT_GROUP_ID = int(os.getenv("SUPPORT_GROUP_ID", 0)) if os.getenv("SUPPORT_GROUP_ID") else 0
