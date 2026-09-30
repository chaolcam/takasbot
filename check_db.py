import asyncio
import asyncpg
import config

async def check():
    conn = await asyncpg.connect(config.DB_URL)
    hashes = await conn.fetch('SELECT * FROM media_hashes')
    print("MEDIA HASHES:", hashes)
    
    seen = await conn.fetch('SELECT * FROM user_seen_media')
    print("USER SEEN MEDIA:", seen)
    
    users = await conn.fetch('SELECT * FROM users')
    print("USERS:", users)
    
    await conn.close()

asyncio.run(check())
