# Persistent people memory

The live dashboard, stream and decision feed remain public. **History → People memory** requires the existing enrollment password (`123456789` by default; administrator name `shashank`). The archive, photographs, CSV download, naming and deletion endpoints all require that password. Credentials and image URLs are held only in browser memory and cleared when history is locked or the page closes.

An unknown face remains denied access. After at least three useful observations, the station attempts a conservative match against stored unknown identities. A confident match retains its `Unknown0001` ID, including after restart. Otherwise it creates a new identity only when the observations agree. Close competing candidates remain unresolved. Co-occurring tracks cannot claim the same unknown ID. Short appearance tracks bridge recognition intervals; tracking IDs are not persistent person IDs. Frame skipping and the existing camera/encoder pipeline remain in place.

The same person is not guaranteed to match across difficult conditions. Low-quality or ambiguous observations may remain labelled Unknown; they must not be treated as evidence for automatically merging identities. Numeric display scores and capture quality are not measured recognition accuracy.

## Capture and representation

The existing Laplacian sharpness, luminance and face-size heuristic gates capture. Gen 2 additionally uses SCRFD detection confidence and its five landmarks, when available, to reject extreme pose and align saved crops. The dlib fallback retains its existing model alignment for embeddings; saved fallback crops use the detected rectangle. There is no dedicated occlusion classifier, independently calibrated pose estimator, super-resolution model, or invented facial detail.

At most five representative JPEG crops (maximum 240 pixels per side) and their normalized 128D embeddings are retained per identity by default. Near-duplicate observations are replaced only by better ones; useful landmark pose differences can retain a separate sample. The operational template is a quality-weighted, normalized embedding centroid. An immutable initial anchor also gates updates to limit gradual template drift. Images are never averaged together. A two-batch queue handles image encoding and persistence on a separate worker. Queue pressure drops archive work rather than waiting for disk writes. Storage errors and dropped batches are exposed in `/api/stats` under `telemetry.unknown_memory`; archive errors also appear in its UI. Native model calls are serialized across workers and enrollment because dlib shares global models.

## Naming and access

Inspect all available photographs, enter the confirmed name, then choose **Confirm identity & access**. This enrolls the aggregate template for normal access under the existing attention, threshold and action policy. It never unlocks anything based solely on an unknown-memory match. Enrollment and the unknown-to-known association commit in one SQLite transaction.

If the name is already enrolled, select **Link to [name]** explicitly. This associates the history with that profile without replacing its enrolled face template. Correcting a confirmed name renames its enrolled profile and retains prior names in the archive's **Previous names** list. Other archive records explicitly linked to the same profile receive that name correction too. Existing access-log entries are not rewritten. A profile can also be reassociated by explicitly selecting another enrolled profile; this does not delete the former enrollment.

## Storage, history and retention

Each generation uses its existing `data/faces.db`. Additive tables `unknown_people`, `unknown_samples`, `unknown_encounters`, and `unknown_name_events` hold identity metadata, JPEGs/embeddings, encounter counts and naming changes. A detection session is a continuous appearance track; a gap longer than the configured tracking timeout starts another encounter. IDs use SQLite's non-reused AUTOINCREMENT sequence.

`data/unknown_identity_history.csv` is an atomic snapshot with one row per unknown ID, assigned name, first/last sighting in ISO UTC, status, detection-session count and enrolled identity ID. SQLite remains authoritative. CSV replacement uses a temporary file, flush/fsync and atomic replace; a failed export leaves the prior CSV intact and is retried by maintenance or the next export. SQLite and the CSV cannot share one atomic transaction. Naming events in SQLite preserve earlier names even though each CSV row shows its latest assignment.

Automatically captured samples, embeddings and matching anchors expire after **seven days without a sighting**. Maintenance runs at startup, at most every minute while the real-camera runtime is running, and before archive reads/changes. A stopped application performs overdue cleanup on its next start. Image requests cannot serve expired samples. Non-biometric ID/name/timestamp/count history stays available. A later return after biometric expiry may receive a new unknown ID because the former matching evidence has been deleted.

A manually confirmed enrolled template follows the existing enrollment retention policy; automatic archive expiry or **Delete automatic captures** does not revoke that enrollment. Manage an enrolled profile separately to revoke its access. Deletion removes the automatic images, embeddings, anchor and encounter tokens. SQLite secure-delete is enabled for archive writes; this is logical application deletion, not a guarantee of erasure from filesystem snapshots, backups or old WAL copies. Manage backups according to the same retention policy. Use one application process per camera/database and keep `data/` private and out of Git.

Automatic collection is enabled for real-camera operation as requested. Use it where the station's applicable consent policy permits capture. Setting `UNKNOWN_CAPTURE_ENABLED=false` pauses collection while maintenance continues. Synthetic cameras and benchmark/evaluation runtimes never collect unknown archives.

## Configuration

Set these in the generation's `.env`, then restart:

| Setting | Default | Meaning |
|---|---:|---|
| `UNKNOWN_CAPTURE_ENABLED` | `true` | Enable automatic capture on a real camera |
| `UNKNOWN_RETENTION_DAYS` | `7` | Automatic biometric retention since last sighting |
| `UNKNOWN_MATCH_THRESHOLD` | `0.04` | Maximum cosine distance to the template and initial anchor |
| `UNKNOWN_MIN_MARGIN` | `0.02` | Required distance gap over the next candidate |
| `UNKNOWN_MIN_QUALITY` | `0.70` | Capture quality gate, separate from the enrollment slider |
| `UNKNOWN_MIN_OBSERVATIONS` | `3` | Useful observations before creating an ID |
| `UNKNOWN_MAX_SAMPLES` | `5` | Retained observations per identity (2–20, at least minimum observations) |
| `UNKNOWN_SAMPLE_INTERVAL_SECONDS` | `0.4` | Minimum spacing between collected observations |
| `UNKNOWN_SAVE_INTERVAL_SECONDS` | `5` | Minimum interval between storage submissions per track |
| `UNKNOWN_TRACK_GAP_SECONDS` | `3` | Track disappearance timeout |

Thresholds are conservative starting points, not calibrated accuracy guarantees. Validate on the Pi with separate known, unknown, re-entry, simultaneous-person, lighting and pose captures. Record false matches, missed matches and runtime throughput before changing thresholds. Raising the distance threshold increases the risk of merging different people.

## Verification

`python scripts/run_tests.py` includes persistent-ID, actual database reopen, multi-person exclusion, ambiguity, quality replacement, expiry, naming/enrollment, explicit linking, correction, CSV failure recovery, authentication, native-call serialization, and bounded slow-storage tests. `node tests/test_unknown_history.js` covers private loading, photos, naming, linking and lock behavior. Fixtures use generated arrays, not real biometric samples. These software tests do not establish recognition accuracy or sustained Raspberry Pi throughput.
