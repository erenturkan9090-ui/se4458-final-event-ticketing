import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, Field

from . import config, event_client, rules, store
from .auth import User, require_organizer, require_user
from .errors import ApiError
from .messaging import publisher

log = logging.getLogger("bookings")

router = APIRouter(prefix="/api/v1/bookings", tags=["bookings"])


class BookingIn(BaseModel):
    ticket_category_id: str = Field(examples=["32138a21-3100-4aa1-9e0d-06fbf4071e02"])
    quantity: int = Field(ge=1, le=10, examples=[2])
    card_number: str = Field(min_length=12, max_length=23, examples=["4242 4242 4242 4242"],
                             description="simulated payment; a card ending in 0002 is declined")


def public_view(item):
    """Booking as the customer sees it (no internal fields)."""
    hidden = {"organizer_id", "correlation_id", "idempotency_key", "user_id"}
    return {k: v for k, v in item.items() if k not in hidden}


def booking_event(item):
    return {
        "booking_id": item["booking_id"],
        "user_id": item["user_id"],
        "user_email": item["user_email"],
        "event_id": item["event_id"],
        "event_name": item["event_name"],
        "starts_at": item["starts_at"],
        "category_name": item["category_name"],
        "quantity": item["quantity"],
        "total_price": item["total_price"],
    }


@router.post("", status_code=201, summary="Book tickets (needs Idempotency-Key header)")
def create_booking(
    body: BookingIn,
    response: Response,
    user: User = Depends(require_user),
    idempotency_key: str = Header(min_length=8, max_length=64, description="a new UUID for each booking attempt"),
    x_request_id: str = Header(default=None),
):
    if user.is_organizer:
        raise ApiError(403, "FORBIDDEN", "organizer accounts cannot book tickets, use a customer account")

    key = f"{user.id}#{idempotency_key}"
    booking_id = rules.new_booking_id()

    # 1. the same request again (double click, retry after timeout) returns the first booking
    seen = store.claim_idempotency_key(key, booking_id)
    if seen:
        if seen["status"] == "DONE":
            response.status_code = 200
            response.headers["Idempotent-Replay"] = "true"
            log.info("repeated request %s -> existing booking %s", idempotency_key, seen["booking_id"])
            return public_view(store.get_booking(seen["booking_id"]))
        raise ApiError(409, "REQUEST_IN_PROGRESS", "this booking request is still being processed")

    # 2. take the tickets from stock (event-service, atomic in PostgreSQL)
    try:
        stock = event_client.reserve(booking_id, body.ticket_category_id, body.quantity, x_request_id)
    except ApiError:
        store.drop_idempotency_key(key)
        raise

    # 3. price is fixed now and stored with the booking, later price changes do not affect it
    subtotal, discount, total = rules.calc_price(stock["unit_price"], body.quantity, config.MEMBER_DISCOUNT)

    # 4. simulated payment; on decline the tickets go back (compensation)
    if not rules.simulate_payment(body.card_number):
        event_client.release(booking_id, x_request_id)
        store.drop_idempotency_key(key)
        log.info("payment declined for %s, stock released", booking_id)
        raise ApiError(402, "PAYMENT_DECLINED", "the card was declined (simulated payment)")

    starts_at = rules.parse_time(stock["starts_at"])
    item = {
        "booking_id": booking_id,
        "user_id": user.id,
        "user_email": user.email,
        "event_id": stock["event_id"],
        "event_name": stock["event_name"],
        "organizer_id": stock["organizer_id"],
        "occurrence_id": stock["occurrence_id"],
        "starts_at": stock["starts_at"],
        "event_date": rules.event_date(starts_at),
        "ticket_category_id": stock["ticket_category_id"],
        "category_name": stock["category_name"],
        "quantity": body.quantity,
        "unit_price": stock["unit_price"],
        "subtotal": str(subtotal),
        "discount_rate": config.MEMBER_DISCOUNT,
        "discount": str(discount),
        "total_price": str(total),
        "card_last4": "".join(c for c in body.card_number if c.isdigit())[-4:],
        "status": "CONFIRMED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "correlation_id": x_request_id or "-",
    }

    # 5. save; if DynamoDB fails the tickets are given back
    try:
        store.put_booking(item)
    except Exception as e:
        log.error("saving booking %s failed, releasing stock: %s", booking_id, e)
        event_client.release(booking_id, x_request_id)
        store.drop_idempotency_key(key)
        raise ApiError(503, "BOOKING_NOT_SAVED", "booking could not be saved, no tickets were taken")
    store.finish_idempotency_key(key)

    # 6. notification work happens later in notification-service (asynchronous)
    publisher.publish("booking.created", "BookingCreated", booking_event(item), x_request_id)
    log.info("booking %s confirmed: %s x %s total %s req=%s", booking_id, body.quantity,
             stock["category_name"], total, x_request_id)
    return public_view(item)


@router.get("", summary="My bookings (newest first, cursor paging)")
def my_bookings(user: User = Depends(require_user), limit: int = Query(default=20, ge=1, le=50),
                cursor: str = None):
    page = store.user_bookings(user.id, limit, cursor)
    page["items"] = [public_view(b) for b in page["items"]]
    return page


@router.get("/organizer/events/{event_id}", summary="Bookings of one of my events (organizer)")
def event_bookings(event_id: str, user: User = Depends(require_organizer),
                   limit: int = Query(default=20, ge=1, le=50), cursor: str = None):
    event = event_client.get_event(event_id)
    if event["organizer_id"] != user.id:
        raise ApiError(403, "FORBIDDEN", "you can only see bookings of your own events")
    page = store.event_bookings(event_id, limit, cursor)
    page["items"] = [{
        "booking_id": b["booking_id"],
        "customer": rules.mask_email(b["user_email"]),
        "starts_at": b["starts_at"],
        "category_name": b["category_name"],
        "quantity": b["quantity"],
        "total_price": b["total_price"],
        "status": b["status"],
        "created_at": b["created_at"],
    } for b in page["items"]]
    return page


@router.get("/{booking_id}", summary="One of my bookings")
def get_booking(booking_id: str, user: User = Depends(require_user)):
    item = store.get_booking(booking_id)
    if not item or item["user_id"] != user.id:
        raise ApiError(404, "NOT_FOUND", "booking not found")
    return public_view(item)


@router.post("/{booking_id}/cancel", summary="Cancel a booking (until 24 hours before the event)")
def cancel_booking(booking_id: str, user: User = Depends(require_user), x_request_id: str = Header(default=None)):
    item = store.get_booking(booking_id)
    if not item or item["user_id"] != user.id:
        raise ApiError(404, "NOT_FOUND", "booking not found")
    now = datetime.now(timezone.utc)
    rules.check_can_cancel(item["status"], rules.parse_time(item["starts_at"]), now, config.CANCEL_HOURS_BEFORE)

    item = store.mark_cancelled(booking_id, now.isoformat())
    released = event_client.release(booking_id, x_request_id)
    publisher.publish("booking.cancelled", "BookingCancelled", booking_event(item), x_request_id)
    log.info("booking %s cancelled, stock released=%s req=%s", booking_id, released, x_request_id)
    return {**public_view(item), "tickets_released": released}
