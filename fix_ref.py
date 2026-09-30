import asyncio
import asyncpg
import ssl

async def main():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    
    conn = await asyncpg.connect('postgresql://neondb_owner:npg_ZUCl17sDMvzn@ep-bold-haze-b17ntvtz-pooler.c-5.eu-central-1.aws.neon.tech/neondb?sslmode=require', ssl=ctx)
    await conn.execute('UPDATE users SET referral_count = COALESCE(referral_count, 0) + 2, photo_tokens = COALESCE(photo_tokens, 0) + 2 WHERE user_id = 7075582251')
    print("Referanslar başarıyla eklendi!")
    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
