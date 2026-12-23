"""Meilisearch index "events".

One search document per event occurrence (date), so that the date, price
and "enough tickets left" filters all apply to the same date.
The index is only for discovery. Booking always checks PostgreSQL.
"""
import logging
from datetime import datetime, timezone

import httpx

from . import config, db, storage
from .errors import ApiError

log = logging.getLogger("search")

INDEX = "events"
http = httpx.Client(base_url=config.MEILI_URL, headers={"Authorization": f"Bearer {config.MEILI_KEY}"}, timeout=3)

SORTS = {
    "date_asc": "starts_at:asc",
    "price_asc": "min_price:asc",
    "price_desc": "min_price:desc",
    "rating_desc": "rating:desc",
}


def setup_index():
    http.post("/indexes", json={"uid": INDEX, "primaryKey": "id"})
    http.patch(f"/indexes/{INDEX}/settings", json={
        "searchableAttributes": ["name", "city", "venue", "category", "description"],
        "filterableAttributes": ["event_id", "category", "city", "starts_at", "min_price", "max_available", "rating"],
        "sortableAttributes": ["starts_at", "min_price", "rating"],
    }).raise_for_status()


def build_docs(event_id):
    rows = db.fetch_all(
        """SELECT e.id AS event_id, e.name, e.description, e.category, e.city, e.venue, e.poster_key,
                  e.rating_avg, e.rating_count, o.id AS occurrence_id, o.starts_at,
                  MIN(c.price) AS min_price, MAX(c.available) AS max_available
           FROM events e
           JOIN occurrences o ON o.event_id = e.id
           JOIN ticket_categories c ON c.occurrence_id = o.id
           WHERE e.id = %s
           GROUP BY e.id, o.id""",
        (event_id,),
    )
    docs = []
    for r in rows:
        docs.append({
            "id": str(r["occurrence_id"]),
            "event_id": str(r["event_id"]),
            "name": r["name"],
            "description": r["description"][:300],
            "category": r["category"],
            "city": r["city"],
            "venue": r["venue"],
            "poster_key": r["poster_key"],
            "rating": float(r["rating_avg"]),
            "rating_count": r["rating_count"],
            "starts_at": int(r["starts_at"].timestamp()),
            "starts_at_iso": r["starts_at"].isoformat(),
            "min_price": float(r["min_price"]),
            "max_available": r["max_available"],
        })
    return docs


def replace_event(event_id):
    """Delete the old documents of the event and add fresh ones (safe to repeat)."""
    docs = build_docs(event_id)
    http.post(f"/indexes/{INDEX}/documents/delete", json={"filter": f'event_id = "{event_id}"'}).raise_for_status()
    if docs:
        http.post(f"/indexes/{INDEX}/documents", json=docs).raise_for_status()
    log.info("search index updated for event %s (%s dates)", event_id, len(docs))


def reindex_all():
    for row in db.fetch_all("SELECT id FROM events"):
        replace_event(row["id"])


def _quote(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_filter(category=None, city=None, date_from=None, date_to=None, tickets=1,
                 price_min=None, price_max=None, min_rating=None, now=None):
    now = now or datetime.now(timezone.utc)
    parts = [f"starts_at >= {int(now.timestamp())}", f"max_available >= {tickets}"]
    if category:
        parts.append(f"category = {_quote(category)}")
    if city:
        parts.append(f"city = {_quote(city)}")
    if date_from:
        parts.append(f"starts_at >= {int(date_from.timestamp())}")
    if date_to:
        parts.append(f"starts_at <= {int(date_to.timestamp())}")
    if price_min is not None:
        parts.append(f"min_price >= {price_min}")
    if price_max is not None:
        parts.append(f"min_price <= {price_max}")
    if min_rating is not None:
        parts.append(f"rating >= {min_rating}")
    return " AND ".join(parts)


def search(q, filter_text, sort, page, page_size):
    body = {"q": q or "", "filter": filter_text, "sort": [SORTS[sort]], "page": page, "hitsPerPage": page_size}
    try:
        resp = http.post(f"/indexes/{INDEX}/search", json=body)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        log.error("search engine error: %s", e)
        raise ApiError(503, "SEARCH_UNAVAILABLE", "search is temporarily unavailable, please try again later")
    result = resp.json()
    items = []
    for hit in result["hits"]:
        hit["poster_url"] = storage.poster_url(hit.pop("poster_key"))
        items.append(hit)
    return {
        "items": items,
        "page": result["page"],
        "page_size": result["hitsPerPage"],
        "total": result["totalHits"],
        "total_pages": result["totalPages"],
    }
