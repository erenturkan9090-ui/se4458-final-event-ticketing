from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from booking_app.errors import ApiError
from booking_app.rules import (calc_price, check_can_cancel, check_review_allowed, event_date, mask_email,
                               new_booking_id, simulate_payment)

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def test_price_with_member_discount():
    assert calc_price("400", 2, "0.15") == (Decimal("800.00"), Decimal("120.00"), Decimal("680.00"))


def test_discount_is_rounded_half_up():
    subtotal, discount, total = calc_price("0.10", 1, "0.15")  # 0.015 -> 0.02
    assert (discount, total) == (Decimal("0.02"), Decimal("0.08"))


def test_card_ending_0002_is_declined():
    assert simulate_payment("4000 0000 0000 0002") is False
    assert simulate_payment("4242-4242-4242-4242") is True


def test_short_card_number_is_invalid():
    with pytest.raises(ApiError) as err:
        simulate_payment("1234")
    assert err.value.status == 400


def test_cancel_allowed_more_than_24h_before():
    check_can_cancel("CONFIRMED", NOW + timedelta(hours=25), NOW, 24)


def test_cancel_too_late():
    with pytest.raises(ApiError) as err:
        check_can_cancel("CONFIRMED", NOW + timedelta(hours=10), NOW, 24)
    assert err.value.code == "TOO_LATE_TO_CANCEL"


def test_cancel_twice_is_rejected():
    with pytest.raises(ApiError) as err:
        check_can_cancel("CANCELLED", NOW + timedelta(days=5), NOW, 24)
    assert err.value.code == "ALREADY_CANCELLED"


def test_review_needs_confirmed_booking():
    bookings = [{"event_id": "e1", "status": "CANCELLED"}, {"event_id": "e2", "status": "CONFIRMED"}]
    check_review_allowed(bookings, "e2")
    with pytest.raises(ApiError) as err:
        check_review_allowed(bookings, "e1")
    assert err.value.status == 403


def test_event_date_uses_turkey_time():
    # 22:30 UTC is already the next day in Turkey (UTC+3)
    assert event_date(datetime(2027, 1, 5, 22, 30, tzinfo=timezone.utc)) == "2027-01-06"


def test_email_is_masked_for_organizers():
    assert mask_email("customer@demo.example.com") == "c***@demo.example.com"
    assert mask_email("broken") == "***"


def test_booking_ids_are_unique():
    ids = {new_booking_id() for _ in range(1000)}
    assert len(ids) == 1000 and all(i.startswith("BK-") for i in ids)
