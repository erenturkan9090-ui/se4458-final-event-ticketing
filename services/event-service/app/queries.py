from . import db
from .errors import ApiError


def get_event_row(event_id):
    row = db.fetch_one("SELECT * FROM events WHERE id = %s", (event_id,))
    if not row:
        raise ApiError(404, "NOT_FOUND", "event not found")
    return row


def load_event(event_id):
    """Event with its dates and ticket categories, as plain JSON-friendly dicts."""
    event = get_event_row(event_id)
    rows = db.fetch_all(
        """SELECT o.id AS occurrence_id, o.starts_at, o.sales_start, o.sales_end,
                  c.id AS category_id, c.name, c.price, c.capacity, c.available
           FROM occurrences o
           LEFT JOIN ticket_categories c ON c.occurrence_id = o.id
           WHERE o.event_id = %s
           ORDER BY o.starts_at, c.price""",
        (event_id,),
    )
    occurrences = {}
    for r in rows:
        occ = occurrences.setdefault(r["occurrence_id"], {
            "id": str(r["occurrence_id"]),
            "starts_at": r["starts_at"].isoformat(),
            "sales_start": r["sales_start"].isoformat(),
            "sales_end": r["sales_end"].isoformat(),
            "ticket_categories": [],
        })
        if r["category_id"]:
            occ["ticket_categories"].append({
                "id": str(r["category_id"]),
                "name": r["name"],
                "price": str(r["price"]),
                "capacity": r["capacity"],
                "available": r["available"],
            })
    return {
        "id": str(event["id"]),
        "organizer_id": event["organizer_id"],
        "name": event["name"],
        "description": event["description"],
        "category": event["category"],
        "city": event["city"],
        "venue": event["venue"],
        "poster_key": event["poster_key"],
        "rating_avg": float(event["rating_avg"]),
        "rating_count": event["rating_count"],
        "updated_at": event["updated_at"].isoformat(),
        "occurrences": list(occurrences.values()),
    }
