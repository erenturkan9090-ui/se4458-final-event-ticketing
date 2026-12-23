# Integration scenarios (section 7.2)

Run against the deployed system (https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com) on 2026-12-23 16:36 (UTC+3) with `python tests/integration/run_scenarios.py`. Request ids can be searched in CloudWatch Logs (`/ticketing/*` log groups).

Result: **9 of 9 passed**

## 1. Authorized and unauthorized event changes - PASS

- **Input:** PUT /api/v1/organizer/events/{id} by the owner, by another organizer, by a customer and without token
- **Expected:** owner 200 and change saved; other organizer 403; customer 403; no token 401
- **Actual:** owner 200 (saved=True); other organizer 403 FORBIDDEN; customer 403; no token 401 (blocked by API Gateway JWT authorizer); description unchanged after rejected calls=True
- **Evidence:** `owner request id I10pYiPzgi0EMww=`
- **Evidence:** `other organizer request id I10pchMlAi0ENqg=`

## 2. Event search and subsequent data update - PASS

- **Input:** search q=jazz&tickets=3&sort=price_asc; then rename the test event and search for the new word
- **Expected:** relevant results only; the renamed event is found after the asynchronous index update
- **Actual:** search returned ['Ege Jazz Night']; new name searchable after 175 ms (PUT answered in 96 ms)
- **Evidence:** `PUT request id I10pjiTUgi0EMoA=`
- **Evidence:** `path: event-service -> RabbitMQ event.updated -> event-worker -> Meilisearch`

## 3. Repeated cached request and data change - PASS

- **Input:** GET /api/v1/events/{id} three times, change a ticket price, GET twice again
- **Expected:** MISS then HIT; after the change the first GET is a MISS with the new price, then HIT
- **Actual:** X-Cache ['MISS', 'HIT', 'HIT', 'MISS', 'HIT'], times ['79ms', '77ms', '77ms', '82ms', '77ms'], price after change 120.00
- **Evidence:** `request ids ['I10pohOAAi0ENqg=', 'I10poh3eAi0ENHQ=', 'I10pphsXAi0EMFg=', 'I10prhOcAi0ENqg=', 'I10pshZSAi0EMSA=']`

## 4. Valid ticket booking and cancellation - PASS

- **Input:** customer books 2 tickets of a 400 TRY category (capacity 10), then cancels
- **Expected:** total 680 (15% member discount), booking stored, available 10 -> 8 -> 10, status CANCELLED
- **Actual:** POST 201 BK-A2DA629C subtotal 800.00 discount 120.00 total 680.00; GET status CONFIRMED; available after booking 8; cancel 200 status CANCELLED; available after cancel 10
- **Evidence:** `booking request id I10pviVLAi0EMoA=`
- **Evidence:** `cancel request id I10pyi1ygi0EMnA=`

## 5. Unavailable tickets; repeated booking - PASS

- **Input:** book 5 tickets when 3 are left; send the same booking twice with one Idempotency-Key
- **Expected:** 409 NOT_ENOUGH_TICKETS; second identical request returns the first booking (200, Idempotent-Replay), stock taken once
- **Actual:** 5 of 3: 409 NOT_ENOUGH_TICKETS; first 201 BK-7227E0FF; repeat 200 BK-7227E0FF replay=true; available 2 (3 - 1)
- **Evidence:** `repeat request id I10p5h6Agi0ENHQ=`

## 6. Concurrent requests for the last ticket - PASS

- **Input:** category with 1 ticket; 15 booking requests sent at the same time (different Idempotency-Keys)
- **Expected:** exactly one 201, all others 409; available ends at 0, never negative
- **Actual:** status codes [201, 409, 409, 409, 409, 409, 409, 409, 409, 409, 409, 409, 409, 409, 409]; available after 0; winner ['BK-55F8EFFF']
- **Evidence:** `stock is taken with UPDATE ... SET available = available - q WHERE id = ? AND available >= q`

## 7. Business event and notification - PASS

- **Input:** customer books 1 ticket; booking-service publishes booking.created to RabbitMQ
- **Expected:** booking answered without waiting for the notification; notification-service stores the notification and logs the simulated e-mail with the same request id
- **Actual:** booking 201 in 125 ms; notification visible after ~96 ms; log lines with request id: 1
- **Evidence:** `2026-12-23 13:36:00,691 INFO notification-service SIMULATED EMAIL to customer@demo.example.com: Your booking BK-05D45132 for QA Test Event (automated tests) (1 x Notify test 163600) is confirmed. Total: 51.00 TRY. req=I10qLhS3gi0ENqg=`

## 8. Automatic scheduled/serverless operation - PASS

- **Input:** EventBridge Scheduler runs Lambda ticketing-upcoming-reminders daily at 09:00 Istanbul; here it is invoked once by hand
- **Expected:** Lambda finds tomorrow's confirmed bookings, writes UpcomingEvent notifications (once) and a CSV report to S3
- **Actual:** schedule cron(0 9 * * ? *) Europe/Istanbul state ENABLED; run summary {'date': '2026-12-24', 'bookings_found': 1, 'confirmed': 1, 'reminders_sent': 0, 'already_sent': 1, 'report': 's3://se4458-ticketing-227404705932/reports/upcoming/2026-12-24.csv'}; CSV has 1 rows; customer has 1 UpcomingEvent notification(s)
- **Evidence:** `event,starts_at,category,bookings,tickets,revenue_try`

## 9. Event image upload and retrieval - PASS

- **Input:** organizer uploads a PNG poster; a customer tries the same; the poster is read with the returned link and with a plain S3 link
- **Expected:** owner upload 200 and object stored in private S3; customer 403; presigned link 200 image/png; unsigned link 403
- **Actual:** upload 200 key posters/ea1cf4e8-e043-4f5e-89d8-8e3af455d13b/fe3914cfc06e41088fdbe0c4204d37da.png; customer upload 403; presigned GET 200 image/png 8374 bytes (same size as uploaded: True); unsigned GET 403
- **Evidence:** `presigned links expire after 1 hour`
