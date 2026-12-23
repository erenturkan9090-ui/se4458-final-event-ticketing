"""Synchronous calls to event-service's internal API (inside the Docker network).

Stock must be checked and taken before we answer the customer, so this
part is synchronous on purpose. Notifications are asynchronous.
"""
import logging

import httpx

from . import config
from .errors import ApiError

log = logging.getLogger("event-client")

http = httpx.Client(base_url=config.EVENT_SERVICE_URL, timeout=5)


def _call(method, path, **kwargs):
    try:
        resp = http.request(method, path, **kwargs)
    except httpx.HTTPError as e:
        log.error("event-service unreachable: %s", e)
        raise ApiError(503, "EVENT_SERVICE_UNAVAILABLE", "ticket stock cannot be checked right now, try again")
    if resp.status_code >= 400:
        try:
            err = resp.json()["error"]
        except Exception:
            err = {"code": "UPSTREAM_ERROR", "message": "event-service error"}
        raise ApiError(resp.status_code, err["code"], err["message"])
    return resp.json()


def reserve(booking_id, ticket_category_id, quantity, request_id=None):
    return _call("POST", "/internal/v1/inventory/reserve",
                 json={"booking_ref": booking_id, "ticket_category_id": ticket_category_id, "quantity": quantity},
                 headers={"X-Request-Id": request_id or "-"})


def release(booking_id, request_id=None):
    """Tries 3 times; returns False if stock could not be given back."""
    for attempt in range(3):
        try:
            _call("POST", "/internal/v1/inventory/release", json={"booking_ref": booking_id},
                  headers={"X-Request-Id": request_id or "-"})
            return True
        except ApiError as e:
            log.warning("release %s failed (try %s): %s", booking_id, attempt + 1, e.message)
    log.error("could not release stock of %s, needs manual fix", booking_id)
    return False


def get_event(event_id):
    return _call("GET", f"/internal/v1/events/{event_id}")
