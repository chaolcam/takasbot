"""Process-local heartbeats; these do not prove end-to-end Telegram delivery."""
from datetime import datetime, timezone

_state = {'polling': None, 'worker': None}

def mark(name):
    _state[name] = datetime.now(timezone.utc)

def snapshot():
    now = datetime.now(timezone.utc)
    return {key: ('🟢 Son faaliyet ' + str(int((now-value).total_seconds())) + ' sn önce' if value else '⚪ Henüz doğrulanmadı') for key,value in _state.items()}
