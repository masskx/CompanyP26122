# Predictive-maintenance batch and events

This is the primary monitoring path: a **precomputed batch** reads the previous day (or an
explicit 24 h window), turns device status intervals into events, stores them in openGauss, and
serves them to the main server / frontend. The synchronous single-station analysis in
[maintenance-analysis.md](maintenance-analysis.md) remains available as an ad-hoc path.

## End-to-end flow

```text
ghmes/signal
  -> ingest_mqtt.py: status/comm normalisation, 3 s duplicate skip, 60 s bucket
  -> IoTDB root.mes
       -> POST /internal/v1/maintenance/batches  (or scripts/analyze_batch.py)
       -> merge status intervals -> events -> comparisons -> LLM explanation
       -> openGauss maintenance_batch + maintenance_event_cache
       -> GET /api/v1/maintenance/...  (frontend / main server)
       -> main server creates a work order
       -> PUT /internal/v1/maintenance/work-orders/{event_id}
       -> human review -> PUT .../{event_id}/review
```

There is **no nightly timer installed in production**. The main server is expected to trigger
the batch; `scripts/analyze_batch.py` can be used manually or by a systemd timer later.

## Triggering a batch

```http
POST /internal/v1/maintenance/batches
```

Body (`BatchRequest`):

```json
{
  "date": "2026-12-03",
  "window_start": null,
  "window_end": null,
  "data_cutoff": null,
  "mqtt_watermark": null,
  "site_id": null,
  "force": false
}
```

- `date`: previous natural day in `ANALYSIS_TIMEZONE`; ignored when a window is supplied.
- `window_start` / `window_end`: explicit window, must both be supplied and include a time
  zone; `start < end`.
- `data_cutoff`: recorded in the batch; defaults to the window end.
- `mqtt_watermark`: recorded for freshness. The CLI can wait for the local watermark first.
- `site_id`: one station only (debugging).
- `force=true`: recompute an already-ready/partial batch after late data.

The call is **synchronous**. A 17-station, 24 h batch with three years of comparison data and
LLM explanations currently takes roughly 90–150 s. The main-server HTTP timeout must be longer
than that. A failed batch returns HTTP 503 with the `BatchRecord`; `partial` is HTTP 200.

CLI equivalent:

```bash
python scripts/analyze_batch.py --date 2026-12-03
python scripts/analyze_batch.py \
  --window-start 2026-12-03T07:35:00+00:00 \
  --window-end 2026-12-04T07:35:00+00:00 --force
```

## Batch status and storage

A `BatchRecord` contains:

```text
batch_id, window {start,end}, data_cutoff, mqtt_watermark,
status (running|ready|partial|failed), versions, error,
created_at, completed_at, events[]
```

openGauss tables:

| Table | Contents |
| --- | --- |
| `maintenance_batch` | batch window, cutoff, watermark, status, versions, error |
| `maintenance_event_cache` | one row per event: ids, site/equipment, risk, health, start/end, open flags, result JSON, comparisons JSON |

Cached batches are retained for `MAINTENANCE_BATCH_RETENTION_DAYS` (default 30). The event cap
is `MAINTENANCE_BATCH_MAX_EVENTS` (default 1000); exceeding it makes the batch `partial`.
A batch with one failed station is `partial`; an unexpected batch/cache failure is `failed`.

## Event rules

### Detector status

- `status=H1`: event, `watch`.
- `status=H2`: event, `inspect`.
- `status=FAULT`: event, `detector.device_fault`, `inspect`.
- `status=OFFLINE`: separate `detector.offline` event, `inspect`.
- `comm=0` with no offline status: `detector.communication_lost`, `inspect`.
- `offline` and communication-loss intervals need **at least
  `EVENT_OFFLINE_MIN_SAMPLES` consecutive samples (default 2)**. A one-sample blip is ignored.
  H1/H2/fault are immediate.
- H1/H2/fault share `event_code=detector.status`; offline and communication events use their
  own codes, so an offline sample cannot absorb a following H1 interval.

### Backup power

- `ac_power=0`: `backup.mains_lost` event, `watch`; voltage is evidence, not a fixed trigger.
- Two mains-loss intervals within `EVENT_MERGE_GAP_SECONDS` (default 600) become one event.
- `BatteryAnalyst` can inspect the voltage trend and upgrade the event, add a
  `BACKUP-VOLTAGE-TREND` finding, and choose a candidate action. A voltage-only decline while
  mains is present is not an event in the batch path.

### Merge, IDs and boundaries

- Intervals on the same site/equipment/risk/event_code with a gap ≤ 600 s are merged.
- `event_id = site:equipment:event_code:event_start_epoch_ms`; long IDs are shortened
  deterministically to ≤ 64 characters.
- H1→H2 keeps the same event ID; the final status/health is the most severe.
- A continuous event across midnight keeps its previous `event_id` and start time by reusing
  the previous batch's `open_at_end` event; `sub_intervals` are combined.
- `open_at_start` / `open_at_end` mark events cut by the batch window.

## Read API

All read timestamps are UTC (`+00:00`); the frontend converts to the local display zone.

```http
GET /api/v1/maintenance/batches/latest
GET /api/v1/maintenance/batches/{batch_id}
GET /api/v1/maintenance/events?site_id=&start=&end=&limit=&offset=
GET /api/v1/maintenance/events/{event_id}
```

Mirrored under `/internal/v1/maintenance/...` for the main server.

The list/batch read endpoints hide events whose **work-order copy** is confirmed or has a
review/archived result by default. Pass `include_handled=true` to include them. Event detail
always returns the event and a `work_order` snapshot:

```json
"work_order": {
  "status": "confirmed",
  "review_outcome": "accurate",
  "reviewed_at": "...",
  "archived_at": "...",
  "updated_at": "...",
  "received_at": "..."
}
```

`work_order` is `null` when the main server has not pushed a copy. The main server remains
authoritative: filtering is only as fresh as the copy pushed through
`PUT /internal/v1/maintenance/work-orders/{event_id}` and `/review`.

`batches/latest` errors:

- 404 `batch_not_ready`;
- 409 `batch_stale` when a requested window does not match the cached batch
  (`allow_stale=true` overrides);
- 503 `batch_running` / `batch_failed`, with `latest_attempt` and `last_ready_batch_id`.

### Event payload

The event result includes:

```text
event_id, event_code, batch_id, site_id, equipment_id, risk_type,
rule_id, code, health_level (watch|inspect), status,
start, end, duration_seconds, open_at_start, open_at_end,
sub_intervals, summary, explanation, explanation_source (model|template),
findings, actions, limitations, comparisons
```

`comparisons` contains the mean/min/max/count for the event interval, the same interval last
month and last year, plus `change_percent`.

The detail endpoint adds:

- `context_series`: whole batch window, 5-minute buckets (288/day), each with
  `avg/min/max/count/in_incident`;
- `incident_series`: the event interval, 1-minute buckets;
- `comparison_series`: `last_month` and `last_year`, each with `context` and `incident`;
- `comparison_windows`: the shifted context/incident start/end.

Backup events currently return `context_series=null` and `incident_series=null` because only
six fixed stations have battery voltage.

## LLM explanation

Every batch event gets an `explanation`:

- `Narrator` writes it from the final `summary`, `findings`, `actions`, `limitations`,
  comparisons, voltage trend and battery judgement.
- `explanation_source=model` when the model output passes validation.
- On model/validation failure the deterministic template is used
  (`explanation_source=template`); the event is never dropped.
- The narrator rejects invented numbers/dates/times. Reasonable rounding is allowed; small
  two-decimal values may differ by up to 5% (e.g. `0.0824 → 0.08`, `0.0943 → 0.09`), while
  coarse one-decimal rounding such as `0.482 → 0.5` is rejected.
- `BatteryAnalyst` is an additional LLM judgment for `backup.mains_lost`; its verdict is
  included as `battery_judgement` in the explanation evidence.

## Work orders

The main server owns work orders and review state. The backend keeps a copy:

```http
PUT /internal/v1/maintenance/work-orders/{event_id}
GET /internal/v1/maintenance/work-orders/{event_id}
GET /internal/v1/maintenance/work-orders
PUT /internal/v1/maintenance/work-orders/{event_id}/review
```

The work-order body must carry the event's `event_id`; path/body mismatch is 422. A push with
an older `updated_at` is reported as `stale`. Review accepts only
`outcome=accurate|needs_revision`, `comment`, and aware timestamps; one latest review is kept,
with no reviewer identity. Review marks the copy `confirmed`; stale reviews return 409.

Confirmed/archived copies are excluded from the default event and batch read responses, so a
frontend refresh does not re-present a completed event. The main server should still use
`event_id` as the unique/idempotency key for its own work orders.

