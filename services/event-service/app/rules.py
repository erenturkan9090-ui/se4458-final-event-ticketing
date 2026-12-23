"""Business rules kept as plain functions so they are easy to unit test."""
from decimal import ROUND_HALF_UP, Decimal

from .errors import ApiError

CATEGORIES = ["concert", "theatre", "sports", "other"]


def member_price(price, discount=0.15):
    """Price for a logged-in customer, rounded to 2 decimals."""
    value = Decimal(str(price)) * (Decimal("1") - Decimal(str(discount)))
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def check_occurrence_dates(starts_at, sales_start, sales_end, now):
    if starts_at <= now:
        raise ApiError(400, "VALIDATION_ERROR", "event date must be in the future")
    if sales_start >= sales_end:
        raise ApiError(400, "VALIDATION_ERROR", "sales start must be before sales end")
    if sales_end > starts_at:
        raise ApiError(400, "VALIDATION_ERROR", "sales must end before the event starts")


def new_available(capacity, available, new_capacity):
    """When an organizer changes the capacity, sold tickets stay sold."""
    sold = capacity - available
    if new_capacity < sold:
        raise ApiError(409, "CAPACITY_TOO_LOW", f"capacity cannot be lower than tickets already sold ({sold})")
    return new_capacity - sold


def check_sales_open(sales_start, sales_end, now):
    if now < sales_start:
        raise ApiError(409, "SALES_NOT_STARTED", "ticket sales for this date have not started yet")
    if now > sales_end:
        raise ApiError(409, "SALES_CLOSED", "ticket sales for this date are closed")


def check_owner(event_organizer_id, user_id):
    if event_organizer_id != user_id:
        raise ApiError(403, "FORBIDDEN", "you can only manage your own events")
