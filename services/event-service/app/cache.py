"""Redis cache for event details (cache-aside).

If Redis is down we log it and fall back to the database, so the
request still works, only slower.
"""
import json
import logging

import redis

from . import config, metrics

log = logging.getLogger("cache")

client = redis.Redis.from_url(config.REDIS_URL, socket_timeout=0.5, socket_connect_timeout=0.5)


def event_key(event_id):
    return f"event:{event_id}"


def get(key):
    if not config.CACHE_ENABLED:
        return None
    try:
        raw = client.get(key)
    except redis.RedisError as e:
        metrics.inc("cache_errors_total")
        log.warning("redis get failed, using database: %s", e)
        return None
    if raw is None:
        metrics.inc("cache_misses_total")
        return None
    metrics.inc("cache_hits_total")
    return json.loads(raw)


def put(key, value):
    if not config.CACHE_ENABLED:
        return
    try:
        client.set(key, json.dumps(value, default=str), ex=config.CACHE_TTL_SECONDS)
    except redis.RedisError as e:
        metrics.inc("cache_errors_total")
        log.warning("redis set failed: %s", e)


def delete(key):
    try:
        client.delete(key)
        metrics.inc("cache_invalidations_total")
    except redis.RedisError as e:
        # the entry will still expire after the TTL
        metrics.inc("cache_errors_total")
        log.warning("redis delete failed, entry expires by TTL: %s", e)
