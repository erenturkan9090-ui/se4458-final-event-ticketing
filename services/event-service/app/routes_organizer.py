import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, UploadFile

from . import cache, db, queries, rules, storage
from .auth import User, require_organizer
from .errors import ApiError
from .messaging import publisher
from .models import CategoryIn, CategoryUpdate, EventIn, OccurrenceIn

log = logging.getLogger("organizer")

router = APIRouter(prefix="/api/v1/organizer", tags=["organizer"])


def event_changed(event_id, reason):
    """Called after every change: drop the cached copy and tell the search indexer."""
    cache.delete(cache.event_key(event_id))
    db.execute("UPDATE events SET updated_at = now() WHERE id = %s", (event_id,))
    publisher.publish("event.updated", "EventUpdated", {"event_id": str(event_id), "reason": reason})


def own_event(event_id, user):
    event = queries.get_event_row(event_id)
    rules.check_owner(event["organizer_id"], user.id)
    return event


def event_of_occurrence(occurrence_id, user):
    row = db.fetch_one("SELECT event_id FROM occurrences WHERE id = %s", (occurrence_id,))
    if not row:
        raise ApiError(404, "NOT_FOUND", "event date not found")
    own_event(row["event_id"], user)
    return row["event_id"]


@router.get("/events", summary="List my events")
def my_events(user: User = Depends(require_organizer)):
    rows = db.fetch_all(
        """SELECT e.id, e.name, e.category, e.city, e.venue, e.rating_avg,
                  MIN(o.starts_at) FILTER (WHERE o.starts_at > now()) AS next_date,
                  COALESCE(SUM(c.capacity), 0) AS capacity,
                  COALESCE(SUM(c.capacity - c.available), 0) AS sold
           FROM events e
           LEFT JOIN occurrences o ON o.event_id = e.id
           LEFT JOIN ticket_categories c ON c.occurrence_id = o.id
           WHERE e.organizer_id = %s
           GROUP BY e.id ORDER BY e.created_at DESC""",
        (user.id,),
    )
    return {"items": rows}


@router.get("/events/{event_id}", summary="Get one of my events with dates and categories")
def get_my_event(event_id: uuid.UUID, user: User = Depends(require_organizer)):
    own_event(event_id, user)
    event = queries.load_event(event_id)
    event["poster_url"] = storage.poster_url(event["poster_key"])
    return event


@router.post("/events", status_code=201, summary="Create an event")
def create_event(body: EventIn, user: User = Depends(require_organizer)):
    event_id = uuid.uuid4()
    db.execute(
        """INSERT INTO events (id, organizer_id, name, description, category, city, venue)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (event_id, user.id, body.name, body.description, body.category, body.city, body.venue),
    )
    log.info("event %s created by %s", event_id, user.id)
    event_changed(event_id, "created")
    return queries.load_event(event_id)


@router.put("/events/{event_id}", summary="Update event information")
def update_event(event_id: uuid.UUID, body: EventIn, user: User = Depends(require_organizer)):
    own_event(event_id, user)
    db.execute(
        """UPDATE events SET name = %s, description = %s, category = %s, city = %s, venue = %s
           WHERE id = %s""",
        (body.name, body.description, body.category, body.city, body.venue, event_id),
    )
    event_changed(event_id, "updated")
    return queries.load_event(event_id)


@router.post("/events/{event_id}/poster", summary="Upload the event poster to S3")
def upload_poster(event_id: uuid.UUID, file: UploadFile = File(...), user: User = Depends(require_organizer)):
    own_event(event_id, user)
    if file.content_type not in storage.ALLOWED_TYPES:
        raise ApiError(400, "VALIDATION_ERROR", "poster must be a jpg, png or webp image")
    data = file.file.read(storage.MAX_BYTES + 1)
    if len(data) > storage.MAX_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", "poster must be 5 MB or smaller")
    key = storage.upload_poster(event_id, data, file.content_type)
    db.execute("UPDATE events SET poster_key = %s WHERE id = %s", (key, event_id))
    event_changed(event_id, "poster")
    return {"poster_key": key, "poster_url": storage.poster_url(key)}


@router.post("/events/{event_id}/occurrences", status_code=201, summary="Add a date to an event")
def add_occurrence(event_id: uuid.UUID, body: OccurrenceIn, user: User = Depends(require_organizer)):
    own_event(event_id, user)
    rules.check_occurrence_dates(body.starts_at, body.sales_start, body.sales_end, datetime.now(timezone.utc))
    occurrence_id = uuid.uuid4()
    db.execute(
        "INSERT INTO occurrences (id, event_id, starts_at, sales_start, sales_end) VALUES (%s, %s, %s, %s, %s)",
        (occurrence_id, event_id, body.starts_at, body.sales_start, body.sales_end),
    )
    event_changed(event_id, "occurrence added")
    return {"id": str(occurrence_id), **body.model_dump()}


@router.put("/occurrences/{occurrence_id}", summary="Change the date or sale period")
def update_occurrence(occurrence_id: uuid.UUID, body: OccurrenceIn, user: User = Depends(require_organizer)):
    event_id = event_of_occurrence(occurrence_id, user)
    rules.check_occurrence_dates(body.starts_at, body.sales_start, body.sales_end, datetime.now(timezone.utc))
    db.execute(
        "UPDATE occurrences SET starts_at = %s, sales_start = %s, sales_end = %s WHERE id = %s",
        (body.starts_at, body.sales_start, body.sales_end, occurrence_id),
    )
    event_changed(event_id, "occurrence updated")
    return {"id": str(occurrence_id), **body.model_dump()}


@router.post("/occurrences/{occurrence_id}/categories", status_code=201, summary="Add a ticket category")
def add_category(occurrence_id: uuid.UUID, body: CategoryIn, user: User = Depends(require_organizer)):
    event_id = event_of_occurrence(occurrence_id, user)
    category_id = uuid.uuid4()
    exists = db.fetch_one("SELECT 1 FROM ticket_categories WHERE occurrence_id = %s AND name = %s",
                          (occurrence_id, body.name))
    if exists:
        raise ApiError(409, "DUPLICATE", "this date already has a category with that name")
    db.execute(
        """INSERT INTO ticket_categories (id, occurrence_id, name, price, capacity, available)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (category_id, occurrence_id, body.name, body.price, body.capacity, body.capacity),
    )
    event_changed(event_id, "category added")
    return {"id": str(category_id), "name": body.name, "price": str(body.price),
            "capacity": body.capacity, "available": body.capacity}


@router.put("/categories/{category_id}", summary="Change price or capacity of a ticket category")
def update_category(category_id: uuid.UUID, body: CategoryUpdate, user: User = Depends(require_organizer)):
    row = db.fetch_one(
        """SELECT c.*, o.event_id FROM ticket_categories c
           JOIN occurrences o ON o.id = c.occurrence_id WHERE c.id = %s""",
        (category_id,),
    )
    if not row:
        raise ApiError(404, "NOT_FOUND", "ticket category not found")
    own_event(row["event_id"], user)

    price = body.price if body.price is not None else row["price"]
    if body.capacity is not None:
        rules.new_available(row["capacity"], row["available"], body.capacity)  # validation message
        # done in SQL so a booking at the same moment is not lost
        updated = db.execute(
            """UPDATE ticket_categories
               SET price = %s, available = available + (%s - capacity), capacity = %s
               WHERE id = %s AND %s >= capacity - available""",
            (price, body.capacity, body.capacity, category_id, body.capacity),
        )
        if updated == 0:
            raise ApiError(409, "CAPACITY_TOO_LOW", "capacity cannot be lower than tickets already sold")
    else:
        db.execute("UPDATE ticket_categories SET price = %s WHERE id = %s", (price, category_id))

    # existing bookings keep their own price; booking-service stores the price it was sold for
    event_changed(row["event_id"], "category updated")
    publisher.publish("inventory.changed", "TicketAvailabilityChanged",
                      {"event_id": str(row["event_id"]), "ticket_category_id": str(category_id)})
    new = db.fetch_one("SELECT id, name, price, capacity, available FROM ticket_categories WHERE id = %s",
                       (category_id,))
    return {**new, "id": str(new["id"]), "price": str(new["price"])}
