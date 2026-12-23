"""event-worker: a second process built from the event-service code.

1. queue event-service.search-sync  (event.updated, inventory.changed)
   -> rebuilds the Meilisearch documents of that event
2. queue event-service.reviews      (review.submitted from booking-service)
   -> stores the new average rating, then refreshes cache and search

Run with:  python -m app.worker
"""
import logging
import threading

from . import cache, db, messaging, search

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("pika").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("event-worker")


def already_processed(conn, message_id):
    """Insert the id; if it was there already the message is a duplicate."""
    inserted = conn.execute(
        "INSERT INTO processed_messages (message_id) VALUES (%s) ON CONFLICT DO NOTHING", (message_id,)
    ).rowcount
    return inserted == 0


def handle_search_sync(message):
    # rebuilding the documents is safe to repeat, so duplicates do no harm here
    search.replace_event(message["data"]["event_id"])


def handle_review(message):
    data = message["data"]
    event_id = data["event_id"]
    with db.pool.connection() as conn, conn.transaction():
        if already_processed(conn, message["message_id"]):
            log.info("duplicate message %s skipped", message["message_id"])
            return
        conn.execute(
            "UPDATE events SET rating_avg = %s, rating_count = %s, updated_at = now() WHERE id = %s",
            (data["rating_avg"], data["rating_count"], event_id),
        )
    log.info("rating of event %s is now %s (%s reviews)", event_id, data["rating_avg"], data["rating_count"])
    cache.delete(cache.event_key(event_id))
    search.replace_event(event_id)


def main():
    db.open_pool()
    search.setup_index()
    # on start, rebuild the whole index: this repairs anything missed while we were down
    search.reindex_all()
    log.info("full reindex done")

    reviews = threading.Thread(
        target=messaging.consume,
        args=("event-service.reviews", ["review.submitted"], handle_review),
        daemon=True,
    )
    reviews.start()
    messaging.consume("event-service.search-sync", ["event.updated", "inventory.changed"], handle_search_sync)


if __name__ == "__main__":
    main()
