# Decision and failure behavior

Recognition requires the pretrained SCRFD and ArcFace models. Their files are checked when loaded.
After installation, inference and enrollment work offline. Enrollment stores a
512-number embedding; it does not retrain the neural network. Empty scenes return no
detections, no access action and no fabricated authentication record.

Missing models, detection/extraction failures and camera read failures are explicit
errors. `/health` returns HTTP 503 when the pipeline is unavailable.

A lost camera is temporary. The video ends, the outage is logged once as
`camera_unavailable`, and the same camera is reopened after 0.5 seconds, then after
longer waits of up to 10 seconds. Nobody can be allowed meanwhile, because no frames
arrive. Recognition resumes with the first new frame. Every other runtime failure
stops submissions and requires resolving the fault and restarting the service. Simulation is opt-in and cannot authorize access or web enrollment.

The match limit is a cosine distance of 0.55, and the next closest person must be 0.10 further
away. These are cautious starting values, not measured on real students. Every stored face
records its model, and faces of another model never take part in matching.

All recognition threads share one DecisionCoordinator. It turns frames into arrivals and
applies the [mess rules](mess.md) to the nearest face. One arrival gives one decision, one
record and at most one door action, however many frames it lasts. PIN and staff approval use
the same rules and also work without a camera. A simulated camera never admits anyone.

The database itself refuses a second counted meal for the same person, day and meal. Unknown
people are recorded once per arrival, after 3 seconds. Empty frames are not access attempts.
Recognition runs without a browser; opening extra streams does not create extra work.

A single wrong match can still count a meal for the wrong person. How often that happens has
not been measured.

## Connecting a door

Before the station starts, set `src.app.app.config['ACCESS_ACTION']` to a function accepting
one `Arrival` (`person_id`, which is None for a guest or snack visitor, `name`, `method`). It must return only when its bounded action
completes, and raise an exception or return False on failure. It should have its own hardware
timeout and safe release. Calls never overlap. Use the driver's actual pins and polarity.
No GPIO wiring is guessed by this software.

The meal and the access record are saved before the door moves. If saving fails, the door stays
closed. An allow decision is a policy result, not proof that a door opened. Outcomes are:
`not_configured` (simulated door), `not_requested`, `pending`, `succeeded` or `failed`. A
`pending` record after a power cut has an uncertain physical outcome and is not retried. If the
door fails after a meal was counted, the person can try again and is let in as a repeat visit.

**Before a real lock:** add protection against printed photos and phone screens, a safe release
and a manual exit. None of these exist yet.

## Database integrity

Every pooled connection enables foreign keys. Identity upsert, actual ID lookup
and enrollment-history insertion commit or roll back together. Startup adds audit
columns and an event-key index to existing databases without removing records.
Old records have null decision/outcome fields; those results cannot be reconstructed.
Existing historical foreign-key violations are not retroactively repaired.
Run `PRAGMA foreign_key_check` on a backup during deployment review.

## Validation order

1. Run software regression tests: `python scripts/run_tests.py`.
2. On the Pi, install the real model and verify camera, enrollment, decisions,
   actuator callback and explicit failure paths.
3. Only after functionality is stable, collect independent labelled captures and
   run the real-image and Pi benchmarks in `benchmarking.md`.

Unit fixtures are not accuracy or performance evidence. The Settings page reports
accuracy as unmeasured until there is an independent evaluation. Current changes
do not certify 50+ identities, >95% accuracy, <300 ms latency or 15-20 inference FPS.
