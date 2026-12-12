import asyncio
import weakref

# Leave database connections available for payments, moderation and health checks.
# Each event loop gets its own semaphore (tests use separate event loops).
_slots = weakref.WeakKeyDictionary()


def delivery_slot():
    loop = asyncio.get_running_loop()
    if loop not in _slots:
        _slots[loop] = asyncio.Semaphore(2)
    return _slots[loop]
