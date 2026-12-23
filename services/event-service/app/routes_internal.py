"""Service-to-service API. nginx does not route /internal, so it is only
reachable inside the Docker network (booking-service calls it)."""
import logging
import uuid
from datetime import datetime, timezone

import psycopg
from fastapi import APIRouter

from . import cache, db, queries, rules
from .errors import ApiError
from .messaging import publisher
from .models import ReleaseIn, ReserveIn

log = logging.getLogger("inventory")

router = APIRouter(prefix="/internal/v1", tags=["internal (Docker network only, not routed by the gateway)"])

RESERVATION_SQL = """
    SELECT r.booking_ref, r.quantity, r.unit_price, r.status,
           c.id AS ticket_category_id, c.name AS category_name,
           o.id AS occurrence_id, o.starts_at, e.id AS event_id, e.name AS event_name, e.organizer_id
    FROM reservations r
    JOIN ticket_categories c ON c.id = r.ticket_category_id
    JOIN occurrences o ON o.id = c.occurrence_id
    JOIN events e ON e.id = o.event_id
    WHERE r.booking_ref = %s"""


def reservation_json(row):
    return {
        "booking_ref": row["booking_ref"],
        "status": row["status"],
        "quantity": row["quantity"],
        "unit_price": str(row["unit_price"]),
        "ticket_category_id": str(row["ticket_category_id"]),
        "category_name": row["category_name"],
        "occurrence_id": str(row["occurrence_id"]),
        "starts_at": row["starts_at"].isoformat(),
        "event_id": str(row["event_id"]),
        "event_name": row["event_name"],
        "organizer_id": row["organizer_id"],
    }


def stock_changed(event_id, category_id):
    cache.delete(cache.event_key(event_id))
    publisher.publish("inventory.changed", "TicketAvailabilityChanged",
                      {"event_id": str(event_id), "ticket_category_id": str(category_id)})


@router.get("/events/{event_id}")
def event_owner(event_id: uuid.UUID):
    event = queries.get_event_row(event_id)
    return {"id": str(event["id"]), "name": event["name"], "organizer_id": event["organizer_id"]}


@router.post("/inventory/reserve")
def reserve(body: ReserveIn):
    """Takes tickets from stock. Safe to call again with the same booking_ref."""
    existing = db.fetch_one(RESERVATION_SQL, (body.booking_ref,))
    if existing:
        log.info("reserve %s repeated, returning the first result", body.booking_ref)
        return reservation_json(existing)

    try:
        category_id = uuid.UUID(body.ticket_category_id)
    except ValueError:
        raise ApiError(400, "VALIDATION_ERROR", "ticket_category_id is not a valid id")

    with db.pool.connection() as conn, conn.transaction():
        cat = conn.execute(
            """SELECT c.id, c.price, c.available, o.sales_start, o.sales_end, o.event_id
               FROM ticket_categories c JOIN occurrences o ON o.id = c.occurrence_id
               WHERE c.id = %s""",
            (category_id,),
        ).fetchone()
        if not cat:
            raise ApiError(404, "NOT_FOUND", "ticket category not found")
        rules.check_sales_open(cat["sales_start"], cat["sales_end"], datetime.now(timezone.utc))

        try:
            conn.execute(
                """INSERT INTO reservations (booking_ref, ticket_category_id, quantity, unit_price, status)
                   VALUES (%s, %s, %s, %s, 'RESERVED')""",
                (body.booking_ref, category_id, body.quantity, cat["price"]),
            )
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "RETRY", "same booking is being processed, try again")

        # The WHERE makes this atomic: two buyers cannot both take the last ticket.
        updated = conn.execute(
            "UPDATE ticket_categories SET available = available - %s WHERE id = %s AND available >= %s",
            (body.quantity, category_id, body.quantity),
        ).rowcount
        if updated == 0:
            # raising here rolls back the reservation row too
            raise ApiError(409, "NOT_ENOUGH_TICKETS", f"only {cat['available']} tickets left in this category")

    log.info("reserved %s x %s for %s", body.quantity, category_id, body.booking_ref)
    stock_changed(cat["event_id"], category_id)
    return reservation_json(db.fetch_one(RESERVATION_SQL, (body.booking_ref,)))


@router.post("/inventory/release")
def release(body: ReleaseIn):
    """Puts tickets back (cancellation or failed booking). Safe to call again."""
    with db.pool.connection() as conn, conn.transaction():
        row = conn.execute(
            """UPDATE reservations SET status = 'RELEASED', released_at = now()
               WHERE booking_ref = %s AND status = 'RESERVED'
               RETURNING ticket_category_id, quantity""",
            (body.booking_ref,),
        ).fetchone()
        if not row:
            return {"booking_ref": body.booking_ref, "released": False}
        event = conn.execute(
            """UPDATE ticket_categories SET available = available + %s WHERE id = %s
               RETURNING (SELECT event_id FROM occurrences WHERE id = occurrence_id) AS event_id""",
            (row["quantity"], row["ticket_category_id"]),
        ).fetchone()

    log.info("released %s tickets of %s", row["quantity"], body.booking_ref)
    stock_changed(event["event_id"], row["ticket_category_id"])
    return {"booking_ref": body.booking_ref, "released": True, "quantity": row["quantity"]}
