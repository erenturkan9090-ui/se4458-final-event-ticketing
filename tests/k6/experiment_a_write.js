// Experiment A (write): ticket booking through API Gateway, VUS virtual users for 30 s.
// One test category with a very large capacity, so rejections are not expected.
// 409 is counted as a business rejection, 5xx / network errors as infrastructure errors.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter } from "k6/metrics";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

const businessRejections = new Counter("business_rejections");
const infraErrors = new Counter("infra_errors");
const throttled = new Counter("throttled_429");

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "30s",
};

export default function () {
  const res = http.post(`${__ENV.API}/api/v1/bookings`,
    JSON.stringify({ ticket_category_id: __ENV.CATEGORY, quantity: 1, card_number: "4242 4242 4242 4242" }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + __ENV.TOKEN,
        "Idempotency-Key": uuidv4(),
      },
      tags: { name: "booking" },
    });
  check(res, { "status 201": (r) => r.status === 201 });
  if (res.status === 409) businessRejections.add(1);
  else if (res.status === 429) throttled.add(1);
  else if (res.status === 0 || res.status >= 500) infraErrors.add(1);
  sleep(1);
}
