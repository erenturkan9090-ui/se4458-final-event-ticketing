from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from event_app.errors import ApiError
from event_app.rules import check_occurrence_dates, check_owner, check_sales_open, member_price, new_available

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def test_member_price_is_15_percent_off():
    assert member_price(500) == Decimal("425.00")


def test_member_price_rounds_to_two_decimals():
    assert member_price("99.99") == Decimal("84.99")  # 84.9915 -> 84.99


def test_occurrence_in_the_past_is_rejected():
    with pytest.raises(ApiError) as err:
        check_occurrence_dates(NOW - timedelta(days=1), NOW - timedelta(days=5), NOW - timedelta(days=2), NOW)
    assert err.value.status == 400


def test_sales_must_end_before_event_starts():
    starts = NOW + timedelta(days=10)
    with pytest.raises(ApiError):
        check_occurrence_dates(starts, NOW, starts + timedelta(hours=1), NOW)


def test_valid_occurrence_dates_pass():
    starts = NOW + timedelta(days=10)
    check_occurrence_dates(starts, NOW, starts - timedelta(hours=2), NOW)


def test_raising_capacity_keeps_sold_tickets():
    # 100 seats, 30 left -> 70 sold; new capacity 120 -> 50 left
    assert new_available(100, 30, 120) == 50


def test_capacity_lower_than_sold_is_rejected():
    with pytest.raises(ApiError) as err:
        new_available(100, 30, 60)
    assert err.value.code == "CAPACITY_TOO_LOW"


@pytest.mark.parametrize("now, code", [
    (NOW - timedelta(days=2), "SALES_NOT_STARTED"),
    (NOW + timedelta(days=2), "SALES_CLOSED"),
])
def test_sales_window(now, code):
    with pytest.raises(ApiError) as err:
        check_sales_open(NOW - timedelta(days=1), NOW + timedelta(days=1), now)
    assert err.value.code == code


def test_other_organizer_cannot_manage_event():
    with pytest.raises(ApiError) as err:
        check_owner("organizer-a", "organizer-b")
    assert err.value.status == 403
