import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from . import rules, store
from .auth import User, require_user
from .errors import ApiError
from .messaging import publisher

log = logging.getLogger("reviews")

router = APIRouter(prefix="/api/v1/reviews", tags=["reviews"])


class ReviewIn(BaseModel):
    event_id: str
    rating: int = Field(ge=1, le=5, examples=[5])
    comment: str = Field(default="", max_length=1000, examples=["Great sound, well organized."])


@router.get("", summary="Reviews of an event (newest first) with the average rating")
def list_reviews(event_id: str, limit: int = Query(default=10, ge=1, le=50), cursor: str = None):
    page = store.event_reviews(event_id, limit, cursor)
    total, count = store.review_stats(event_id)
    return {
        "event_id": event_id,
        "rating_avg": round(total / count, 2) if count else 0,
        "rating_count": count,
        "items": [{"rating": r["rating"], "comment": r["comment"], "author": rules.mask_email(r["user_email"]),
                   "created_at": r["created_at"]} for r in page["items"]],
        "next_cursor": page["next_cursor"],
    }


@router.post("", status_code=201, summary="Review an event (needs a booking for it, once per event)")
def add_review(body: ReviewIn, user: User = Depends(require_user), x_request_id: str = Header(default=None)):
    if user.is_organizer:
        raise ApiError(403, "FORBIDDEN", "organizers cannot review events")
    rules.check_review_allowed(store.user_bookings_for_event(user.id, body.event_id), body.event_id)

    item = {
        "event_id": body.event_id,
        "user_id": user.id,
        "user_email": user.email,
        "rating": body.rating,
        "comment": body.comment.strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    total, count = store.add_review(item)
    average = round(total / count, 2)

    # event-service keeps a copy of the average for search and the details page
    publisher.publish("review.submitted", "ReviewSubmitted",
                      {"event_id": body.event_id, "rating": body.rating, "rating_avg": average, "rating_count": count},
                      x_request_id)
    log.info("review by %s for %s, average now %s (%s)", user.id, body.event_id, average, count)
    return {"event_id": body.event_id, "rating": body.rating, "rating_avg": average, "rating_count": count}
