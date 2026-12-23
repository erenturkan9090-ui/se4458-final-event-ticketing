import time
import uuid
from datetime import date, datetime, time as dtime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Response

from . import cache, config, metrics, queries, rules, search, storage
from .auth import optional_user
from .errors import ApiError

router = APIRouter(prefix="/api/v1/events", tags=["events (public)"])


@router.get("/search", summary="Search events (Meilisearch)")
def search_events(
    q: Optional[str] = Query(default=None, max_length=100, description="words in event name or location"),
    category: Optional[Literal["concert", "theatre", "sports", "other"]] = None,
    city: Optional[str] = Query(default=None, max_length=60),
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    tickets: int = Query(default=1, ge=1, le=10, description="only dates with at least this many tickets left"),
    price_min: Optional[float] = Query(default=None, ge=0),
    price_max: Optional[float] = Query(default=None, ge=0),
    min_rating: Optional[float] = Query(default=None, ge=0, le=5),
    sort: Literal["date_asc", "price_asc", "price_desc", "rating_desc"] = "date_asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
):
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "VALIDATION_ERROR", "date_from must be before date_to")
    if price_min is not None and price_max is not None and price_min > price_max:
        raise ApiError(400, "VALIDATION_ERROR", "price_min must be lower than price_max")
    start = datetime.combine(date_from, dtime.min, timezone.utc) if date_from else None
    end = datetime.combine(date_to, dtime.max, timezone.utc) if date_to else None
    filter_text = search.build_filter(category, city, start, end, tickets, price_min, price_max, min_rating)
    return search.search(q, filter_text, sort, page, page_size)


@router.get("/{event_id}", summary="Event details (Redis cache-aside)")
def event_details(event_id: uuid.UUID, response: Response, user=Depends(optional_user)):
    started = time.perf_counter()
    key = cache.event_key(event_id)
    event = cache.get(key)
    if event is None:
        event = queries.load_event(event_id)
        cache.put(key, event)
        response.headers["X-Cache"] = "MISS" if config.CACHE_ENABLED else "DISABLED"
    else:
        response.headers["X-Cache"] = "HIT"

    # personal parts are added after the cache, so the cached copy is the same for everyone
    event = dict(event)
    event.pop("organizer_id")
    event["poster_url"] = storage.poster_url(event.pop("poster_key"))
    event["member_discount"] = user is not None
    if user:
        for occ in event["occurrences"]:
            for cat in occ["ticket_categories"]:
                cat["member_price"] = str(rules.member_price(cat["price"], config.MEMBER_DISCOUNT))
    metrics.inc("event_details_seconds_sum", time.perf_counter() - started)
    return event
