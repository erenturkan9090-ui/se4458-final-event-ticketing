// Experiment A (read): event search through API Gateway, VUS virtual users for 30 s.
// Each user searches, then waits 1 s (think time), so the request rate grows with the user count.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter } from "k6/metrics";

const infraErrors = new Counter("infra_errors");
const throttled = new Counter("throttled_429");
const words = ["jazz", "hamlet", "derby", "rock", "stand", "izmir", "istanbul", "ankara", ""];

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "30s",
};

export default function () {
  const q = words[Math.floor(Math.random() * words.length)];
  const tickets = 1 + Math.floor(Math.random() * 3);
  const res = http.get(`${__ENV.API}/api/v1/events/search?q=${q}&tickets=${tickets}`, { tags: { name: "search" } });
  check(res, { "status 200": (r) => r.status === 200 });
  if (res.status === 429) throttled.add(1);
  else if (res.status === 0 || res.status >= 500) infraErrors.add(1);
  sleep(1);
}
