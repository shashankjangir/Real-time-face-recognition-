# Architecture and API

[Back to the project](../README.md)

## Current data flow

```mermaid
flowchart LR
    Camera[Picamera2 / USB / synthetic] --> Capture[Camera acquisition thread]
    Capture --> Buffer[Latest frame buffer]
    Buffer --> Encoder[One JPEG encoder]
    Encoder --> Cache[Shared latest JPEG]
    Cache --> Stream[MJPEG viewers]
    Buffer --> Producer[Single frame submission thread]
    Producer --> Queue[Every third frame / drop-oldest queue]
    Queue --> Workers[Recognition workers]
    Workers --> Match[Face embeddings and cosine matching]
    Match --> Decision[Shared policy and action coordinator]
    Decision --> Overlay[Cached decisions and action outcomes]
    Overlay --> Encoder
    Decision --> DB[(SQLite WAL)]
    DB --> API[History / statistics / CSV endpoints]
```

Recognition receives uniquely numbered camera frames from one background producer.
Viewing the stream is optional and extra viewers do not submit duplicate work.
A single encoder publishes unique JPEG frames to a shared cache. Slow viewers skip
frames without blocking the encoder. Delivery timestamps use a monotonic clock;
stale work and older completions are dropped before action/publication.
The Pi evaluator instantiates this same runtime with a temporary gallery database
and no physical actuator. See [measurement scope](benchmarking.md).

## Modules

| Module | Responsibility |
| --- | --- |
| `src/app.py` | Flask routes, pipeline startup and MJPEG responses. |
| `src/templates/`, `src/static/` | Pages, styles, interactions and the bundled font. See [screen design](design.md). |
| `src/runtime.py` | Shared web/benchmark lifecycle, producer, encoder, timestamped decisions and telemetry. |
| `src/camera.py` | Threaded latest-frame capture and camera backends. |
| `src/face_model.py` | SCRFD detection, face alignment and ArcFace. |
| `src/recognition_engine.py` | Detection, embedding matching, overlays, queue, workers. |
| `src/people.py`, `src/people_import.py` | People, faces, PINs and list import. |
| `src/visits.py`, `src/access.py` | Arrivals from frames; one decision and door action per arrival. |
| `src/meals.py`, `src/fees.py`, `src/reports.py` | Mess rules, fees, Excel files and semester close. |
| `src/coupons.py` | Prepaid coupon balances and items. |
| `src/housekeeping.py` | Clearing old photos and daily backups. |
| `src/auth.py`, `src/routes/` | Accounts, roles, and the account and people pages. |
| `src/migrations.py` | Database layout and conversion. |
| `src/enroll.py` | Single-face validation, quality measurement, SQLite persistence. |
| `src/database.py` | Connection pool, schema, indexed queries, sessions, logging. |
| `src/utils.py` | CSV audit reports and traffic analytics. |
| `src/config.py` | Paths, environment variables, and tuning constants. |
| `src/benchmark.py` | Labelled real-image evaluation and Pi 5 camera measurement. |

Recognition uses two pretrained models: SCRFD finds faces, and ArcFace describes each with
512 numbers (`src/face_model.py`). The earlier dlib engine is in `archive/dlib-engine/`. Missing
models and extraction errors are reported; no fabricated boxes or embeddings
are produced. A single background producer submits camera frame IDs independently
of browser clients. All workers share arrivals, rules and door coordination
in `src/access.py`. See [decision behavior](decision-safety.md).

## Storage

SQLite contains `meal_records`, `guest_meals`, `snack_visits`, `coupon_items`, `coupon_entries`, `meal_photos`, `meal_corrections`, `rebates`, `attempts`,
`fee_rates`, `settings`, `people`, `face_templates`, `person_photos`, `users`, `logins`, `audit_log`,
`access_log`, `sessions` and `performance_metrics`. Matching uses up to five faces per
person. `src/migrations.py` holds the layout and converts older databases after a backup. Database and
embedding paths are relative to the repository through `src/config.py`, rather
than the shell's current directory.

## HTTP API

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/`, `/history`, `/reports` | GET | Goes to the staff page; history; files, fees and semester close. |
| `/stream.mjpg` | GET | Annotated MJPEG stream. |
| `/api/stats` | GET | Current telemetry and aggregate history. |
| `/api/logs` | GET | History filters: `q` (part of a name or roll number), `name`, `decision`, `hours` (1-8784), `limit` (1-500), `offset`. |
| `/api/csv` | GET | CSV export filters: `name`, `hours` (1-8784). Nothing is saved on the station. |
| `/people`, `/accounts`, `/account`, `/login` | GET | Pages. |
| `/api/login`, `/api/logout`, `/api/account/password` | POST | Own login. |
| `/api/accounts`, `/api/accounts/<id>` | GET, POST, PATCH | Manage accounts. |
| `/api/people` | GET, POST | Search (`q`, `show`, `offset`, 50 per page) and add. |
| `/api/people/<id>` | GET, PATCH, DELETE | Details. |
| `/api/people/<id>/faces` | POST, DELETE | Capture or upload a face; remove all faces. |
| `/api/people/<id>/photo`, `/pin`, `/close`, `/reopen` | GET, PUT, POST, POST | Photo, PIN and account state. |
| `/door`, `/api/door`, `/api/door/pin`, `/roll`, `/help` | GET, POST | Door screen. |
| `/staff`, `/api/staff`, `/api/staff/approve`, `/guest`, `/camera`, `/dismiss` | GET, POST | Staff page. |
| `/api/meals/<id>/not-this-person` | POST | Cancel a wrong meal of today. |
| `/api/people/<id>/meals`, `/file`, `/corrections`, `/rebates` | GET, POST | Meals of one person. |
| `/settings`, `/api/settings`, `/api/reports/month`, `/api/semester/export`, `/close` | GET, PUT, POST | Mess settings and files. |
| `/api/people/<id>/coupons`, `/booklet`, `/spend`, `/api/coupons/<id>/undo` | GET, POST | Coupon balance of one person. |
| `/api/coupon-items`, `/api/coupon-items/<id>` | GET, POST, PATCH | Items paid with coupons. |
| `/api/people/import` | POST | Preview a list, or save it with the preview's `token`. |
| `/health` | GET | Basic service status. |

Out-of-range values return HTTP 400. Every address except `/login`, `/api/login`, static
files and `/health` needs a login; see [roles](accounts.md). Requests that change something
also need the header `X-Station: 1`, which other websites cannot send. See
[benchmarking](benchmarking.md) for telemetry limitations.
