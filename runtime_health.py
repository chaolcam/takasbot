"""Process-local heartbeats; these do not prove end-to-end Telegram delivery."""
from datetime import datetime, timezone

_state = {'polling': None, 'worker': None, 'event': None}
_poll_error = None

def mark(name):
    _state[name] = datetime.now(timezone.utc)

def polling_error(error):
    global _poll_error
    _poll_error = type(error).__name__

def polling_ok():
    global _poll_error
    _poll_error = None
    mark('polling')

def snapshot():
    now = datetime.now(timezone.utc)
    result = {key: ('🟢 Son faaliyet ' + str(int((now-value).total_seconds())) + ' sn önce' if value and (now-value).total_seconds() < 120 else '⚠️ Son faaliyet 120 saniyeden eski' if value else '⚪ Henüz doğrulanmadı') for key,value in _state.items()}
    if _poll_error:
        result['polling'] = '🔴 Son istek başarısız: ' + _poll_error
    return result


class PollingHealthMiddleware:
    async def __call__(self, make_request, bot, method):
        from aiogram.methods import GetUpdates
        if not isinstance(method, GetUpdates):
            return await make_request(bot, method)
        try:
            response = await make_request(bot, method)
        except Exception as exc:
            polling_error(exc)
            raise
        polling_ok()
        return response
