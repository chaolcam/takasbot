import json
from collections.abc import Mapping
from aiogram.fsm.storage.base import BaseStorage, StorageKey, StateType
from aiogram.fsm.state import State


def key_text(key: StorageKey) -> str:
    return json.dumps([key.bot_id, key.chat_id, key.user_id, key.thread_id,
                       key.business_connection_id, key.destiny], separators=(',', ':'))


class PostgresStorage(BaseStorage):
    def __init__(self, pool):
        self.pool = pool

    async def set_state(self, key: StorageKey, state: StateType = None):
        value = state.state if isinstance(state, State) else state
        async with self.pool.acquire() as conn:
            await conn.execute('''INSERT INTO fsm_storage (storage_key, state) VALUES ($1, $2)
                ON CONFLICT (storage_key) DO UPDATE SET state = $2, updated_at = NOW()''', key_text(key), value)

    async def get_state(self, key: StorageKey):
        async with self.pool.acquire() as conn:
            return await conn.fetchval('SELECT state FROM fsm_storage WHERE storage_key = $1', key_text(key))

    async def set_data(self, key: StorageKey, data: Mapping):
        async with self.pool.acquire() as conn:
            await conn.execute('''INSERT INTO fsm_storage (storage_key, data) VALUES ($1, $2::jsonb)
                ON CONFLICT (storage_key) DO UPDATE SET data = $2::jsonb, updated_at = NOW()''', key_text(key), json.dumps(dict(data)))

    async def get_data(self, key: StorageKey):
        async with self.pool.acquire() as conn:
            value = await conn.fetchval('SELECT data FROM fsm_storage WHERE storage_key = $1', key_text(key))
        return json.loads(value) if isinstance(value, str) else dict(value or {})

    async def update_data(self, key: StorageKey, data: Mapping):
        async with self.pool.acquire() as conn:
            value = await conn.fetchval('''INSERT INTO fsm_storage (storage_key, data) VALUES ($1, $2::jsonb)
                ON CONFLICT (storage_key) DO UPDATE SET data = fsm_storage.data || $2::jsonb, updated_at = NOW()
                RETURNING data''', key_text(key), json.dumps(dict(data)))
        return json.loads(value) if isinstance(value, str) else dict(value)

    async def close(self):
        pass  # pool lifecycle belongs to main
