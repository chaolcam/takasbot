"""Parse an archive message reference without trusting links to another chat."""
import re


def archive_message_id(details, chat_id):
    text=(details or '').strip()
    chat=str(chat_id)
    match=re.search(r'https?://t\.me/c/(\d+)/(\d+)(?:/(\d+))?',text)
    if match:
        if not chat.startswith('-100') or match.group(1)!=chat[4:]: return None
        return int(match.group(3) or match.group(2))
    if text.isdigit():return int(text)
    match=re.search(r'\b(?:id|mesaj(?:\s+id)?)\s*[:#]\s*(\d+)\b',text,flags=re.IGNORECASE)
    return int(match.group(1)) if match else None
