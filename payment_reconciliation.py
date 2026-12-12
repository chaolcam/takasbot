import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from handlers.store import apply_payment

logger = logging.getLogger(__name__)


async def reconcile_payments(bot, pool):
    async with pool.acquire() as conn:
        checkpoint = await conn.fetchrow('SELECT activated_at, checked_at FROM payment_reconciliation WHERE singleton = TRUE')
    cutoff = max(checkpoint['activated_at'], checkpoint['checked_at'] - timedelta(minutes=10))
    scan_started = datetime.now(timezone.utc)
    offset, limit = 0, 100
    while True:
        page = await bot.get_star_transactions(offset=offset, limit=limit)
        records = page.transactions
        for transaction in records:
            if transaction.date < cutoff or transaction.source is None:
                continue
            source = transaction.source
            payload = getattr(source, 'invoice_payload', None)
            user = getattr(source, 'user', None)
            if getattr(source, 'transaction_type', None) != 'invoice_payment' or not payload or not user:
                continue
            payment = SimpleNamespace(invoice_payload=payload, currency='XTR',
                telegram_payment_charge_id=transaction.id, total_amount=transaction.amount)
            try:
                confirmation = await apply_payment(payment, user.id, pool)
                if confirmation:
                    try:
                        await bot.send_message(user.id, confirmation)
                    except Exception:
                        logger.warning('Reconciled payment notification failed for %s', user.id, exc_info=True)
            except ValueError:
                logger.exception('Unsupported Stars transaction payload: %s', transaction.id)
        if len(records) < limit:
            break
        offset += len(records)
        if offset >= 10000:
            raise RuntimeError('Payment reconciliation page limit reached; checkpoint preserved')
    async with pool.acquire() as conn:
        await conn.execute('UPDATE payment_reconciliation SET checked_at = GREATEST(checked_at, $1) WHERE singleton = TRUE', scan_started)


async def run_payment_reconciliation(bot, pool):
    while True:
        try:
            await reconcile_payments(bot, pool)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Payment reconciliation failed; it will be retried')
        await asyncio.sleep(300)
