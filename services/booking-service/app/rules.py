"""Booking business rules as plain functions (easy to unit test)."""
import secrets
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from .errors import ApiError

TURKEY = timezone(timedelta(hours=3))  # no daylight saving in Turkey since 2016
TWO_PLACES = Decimal("0.01")


def new_booking_id():
    return "BK-" + secrets.token_hex(4).upper()


def calc_price(unit_price, quantity, discount_rate):
    """Returns subtotal, discount and total as Decimal with 2 decimals."""
    subtotal = (Decimal(str(unit_price)) * quantity).quantize(TWO_PLACES)
    discount = (subtotal * Decimal(str(discount_rate))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    return subtotal, discount, subtotal - discount


def simulate_payment(card_number):
    """No real payment. Test card ending in 0002 is declined, every other card is accepted."""
    digits = "".join(ch for ch in (card_number or "") if ch.isdigit())
    if len(digits) < 12:
        raise ApiError(400, "VALIDATION_ERROR", "card number must have at least 12 digits")
    return not digits.endswith("0002")


def check_can_cancel(status, starts_at, now, hours_before):
    if status != "CONFIRMED":
        raise ApiError(409, "ALREADY_CANCELLED", "this booking is already cancelled")
    if starts_at - now < timedelta(hours=hours_before):
        raise ApiError(409, "TOO_LATE_TO_CANCEL",
                       f"bookings can be cancelled until {hours_before} hours before the event")


def check_review_allowed(user_bookings, event_id):
    """A customer may review an event only if they have a confirmed booking for it."""
    for b in user_bookings:
        if b["event_id"] == event_id and b["status"] == "CONFIRMED":
            return
    raise ApiError(403, "NOT_ELIGIBLE", "only customers with a booking for this event can review it")


def event_date(starts_at):
    """Local (Turkey) calendar day of the event, used by the reminder Lambda."""
    return starts_at.astimezone(TURKEY).strftime("%Y-%m-%d")


def mask_email(email):
    name, _, domain = (email or "").partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


def parse_time(text):
    return datetime.fromisoformat(text)
