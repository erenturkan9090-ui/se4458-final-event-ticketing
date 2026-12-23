// Experiment B: event details (the Redis cache-aside endpoint) with the same load and data,
// run once with CACHE_ENABLED=false and once with CACHE_ENABLED=true (started with an empty cache).
// The X-Cache header of every response is counted, so cold misses and warm hits are visible.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter } from "k6/metrics";

const hits = new Counter("cache_hit");
const misses = new Counter("cache_miss");
const disabled = new Counter("cache_disabled");
const infraErrors = new Counter("infra_errors");
const ids = __ENV.EVENT_IDS.split(",");

export const options = {
  vus: Number(__ENV.VUS || 50),
  duration: __ENV.DURATION || "60s",
};

export default function () {
  const id = ids[Math.floor(Math.random() * ids.length)];
  const res = http.get(`${__ENV.API}/api/v1/events/${id}`, { tags: { name: "details" } });
  check(res, { "status 200": (r) => r.status === 200 });
  const cache = res.headers["X-Cache"];
  if (cache === "HIT") hits.add(1);
  else if (cache === "MISS") misses.add(1);
  else if (cache === "DISABLED") disabled.add(1);
  if (res.status === 0 || res.status >= 500 || res.status === 429) infraErrors.add(1);
  sleep(0.5);
}
