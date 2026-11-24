import asyncio
import json
import logging
import os
from urllib.request import Request, urlopen

import psycopg

from .db import connect


logger = logging.getLogger(__name__)


def enabled():
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def deliver_one():
    with connect() as db:
        row = db.execute(
            """
            SELECT id, body, attempts FROM telegram_outbox
            WHERE sent_at IS NULL AND attempts < 8 AND next_attempt <= now()
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
            """
        ).fetchone()
        if row is None:
            return False
        body = json.dumps({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": row["body"]})
        url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage"
        try:
            request = Request(url, data=body.encode(), headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                if not json.load(response).get("ok"):
                    raise ValueError("Telegram rejected the message")
        except (OSError, ValueError):
            # Request details contain the bot token and should stay out of logs.
            logger.warning("Telegram delivery %s failed (attempt %s)", row["id"], row["attempts"] + 1)
            db.execute(
                """
                UPDATE telegram_outbox SET attempts = attempts + 1,
                    next_attempt = now() + make_interval(secs => %s) WHERE id = %s
                """,
                (min(3600, 15 * 2 ** row["attempts"]), row["id"]),
            )
        else:
            db.execute("UPDATE telegram_outbox SET sent_at = now(), body = '' WHERE id = %s", (row["id"],))
        return True


async def run_worker():
    while True:
        try:
            if await asyncio.to_thread(deliver_one):
                continue
        except psycopg.Error:
            logger.warning("Telegram outbox is temporarily unavailable")
        await asyncio.sleep(5)
