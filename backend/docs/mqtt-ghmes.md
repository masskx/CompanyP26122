# MQTT: the main server's ghmes topics

The main server (GHMES) publishes on its broker. The compute service subscribes to two of its
topics:

| Topic | Content | Here |
| --- | --- | --- |
| `ghmes/signal` | aggregated real-time data: one JSON array with every signal | stored in IoTDB |
| `ghmes/server/status` | heartbeat `{"name", "running", "timestamp"}` | `_sys.ghmes.server_running`, shown in `/health` |
| `ghmes/device/%s`, `ghmes/alarm`, `ghmes/connection/changed` | per-device data, alarms, connection changes | not subscribed (no samples yet) |
| `ghmes/cmd/request`, `ghmes/cmd/response` | commands between clients and the main server | not used |

They are read by `app/ingestion/ghmes.py` (`INGEST_PARSER=ghmes`, the default). Two files
decide how:
- the profile `data/mqtt/ghmes.json` (`INGEST_GHMES_FILE`): which fieldName goes where, status
  codes and texts;
- `data/stations.json`: which station or source each `signalCode` is.

`data/mqtt/ghmes.example.jsonl` holds the main server's sample of 2026-11-30, its heartbeat,
and a synthetic normal snapshot of the same shape.

## Broker and client

The ingester connects with `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME` and `MQTT_PASSWORD`. Put
the password in `.env` only.
- **`MQTT_CLIENT_ID` must be unique.** The main server itself connects as `ghmes-server`; a
  second client with the same id disconnects it. `.env.example` uses `ghmes-compute-ingest`.
- **Persistent session:** a fixed id gives one, so the broker keeps QoS 1 messages while the
  ingester restarts.
- **Local development:** the Mosquitto container in `deploy/` allows anonymous clients.

## Publication cadence and de-duplication

The device samples every **60 s**, but the main server publishes the same snapshot on
`ghmes/signal` every **3 s** until the next device sample. The ingester therefore de-duplicates
before writing IoTDB (`INGEST_SAMPLE_INTERVAL_SECONDS=60`):

- **Message level:** identical `topic + payload` is skipped; the statistics count `duplicates`.
- **Series level:** at most one measurement per `(site, device, metric)` per 60 s bucket; skipped
  repeats count `downsampled`.
- Write failures are retried; the bucket state advances only after a successful write.
- The MQTT watermark still follows the newest consumed `dataTime`, independent of how many
  repeated snapshots are skipped.

The same pipeline can be used in tests with a 3 s repeater:
`python scripts/simulate.py --target mqtt --publish-interval 3` (a test broker, never the
production feed).

## The signal message

The payload is a JSON array with one **signal** per monitored object; all share the same
`dataTime`.

| Key | Example | Use |
| --- | --- | --- |
| `signalCode` | `sig-001` | identifies the object (`signal_code` in `data/stations.json`) |
| `signalName` | `AS01-三废区` | fallback: the station id is its start |
| `bizSystem` | `固定子站` / `环境监测车` / `气象塔` / `废液采样站` | station or auxiliary source |
| `dataTime` | `2026-11-30 15:44:47` | sample time; no zone, so read in `Asia/Shanghai` |
| `channels[]` | `deviceCode`, `fieldName`, `value`, `unit`, `kind`, `status`, `commStatus` | one reading each |

The sample has 24 signals: 17 stations of three kinds and 7 auxiliary sources.

**Full stations** — AS01–AS03, BS01–BS03 (`deviceCode` `station1`…`station6`):

| fieldName | Stored as |
| --- | --- |
| `gamma_instant` / `gamma_avg` / `gamma_std` (μGy/h) | `<site>-DET-01.dose_rate` / `dose_rate_avg` / `dose_rate_std` |
| `gamma_status` | detector `status` |
| `total_status` | `<site>-ENV-01.station_status` |
| `power_status` | `<site>-BAT-01.power_status` (raw code) and `ac_power` |
| `battery_voltage` | `<site>-BAT-01.battery_voltage` |
| `cabin_door`, `cabin_temp`, `cabin_humidity` | `<site>-ENV-01.door`, `shelter_temp`, `shelter_humidity` |
| `carbon_status`, `tritium_status` (AS01, AS03, BS02 only) | `carbon_sampler`, `tritium_sampler` (raw codes) |
| `lat`, `lng` | `latitude`, `longitude` |
| `aerosol_status`, `dust_status` (AS03, BS02) | `aerosol_status`, `dust_status` (raw vendor codes) |

**高温堆 stations** — AS11–AS13, BS11–BS15. Their channels come from two devices:
- **`gwd` (高温堆):**
  - `gamma_avg`, labelled 剂量率 with no unit, is the only dose-rate reading. It is stored as
    `dose_rate`, which the rules use, and as `dose_rate_avg`.
  - `gamma_status` → detector `status`.
  - `conn_way` (通讯状态) → `link_status`, the raw code.
- **`hnDCS` (华能DCS):** `precipitation` → `rainfall` (not at AS13), and `wind_speed`,
  `wind_direction`, `wind_pressure`.

**华能新增子站1–3** (`hnDCS` only): the same fields. Their names carry no station code, so
`data/stations.json` calls them HN01–HN03 and identifies them by `signal_code` (sig-023 to
sig-025).

**Auxiliary sources** are stored as reported at `root.mes.<id>.<equipment>.<fieldName>`, with a
`comm` series. They have no maintenance rules, and are read through
`GET /api/v1/auxiliary[/{id}[/telemetry?field=]]`:
- `M01`, 环境监测车;
- `MET01`, the 100 m weather tower;
- `WS01`–`WS05`, 废液采样站1–5, with `power_status` 市电状态 and `fault_status` 故障状态.

**Per-device meaning.** The profile's `device_channels` maps a field per `deviceCode` before
the general `channels`. That is how `gamma_avg` means "average" on a full station but "the dose
rate" on `gwd` and `hnDCS`.

## Status, communication and problems

**Status channels:** the channel's `status` text (e.g. `正常`, `二级报警`) is used first, then
the numeric code.

**How the batch uses them:** H1, H2, fault and offline detector statuses become events
(`H1/H2/fault` in `detector.status`; offline in `detector.offline`). A communication fault
(`comm=0`) with no offline status becomes `detector.communication_lost`. H1/H2/fault are
immediate; offline/communication events require at least two consecutive samples by default
(`EVENT_OFFLINE_MIN_SAMPLES=2`). `total_status` (`station_status`) is stored but is not a
separate event. See [maintenance-batch.md](maintenance-batch.md#event-rules).

**`commStatus`:**
- **`通讯故障`** (or another `comm_fault` text): the values are placeholders, so they are not
  stored. The detector gets `comm = 0` and `status = offline`, and the station gets
  `station_status = offline`. Otherwise the zeros would look like real readings and trigger
  the stuck-reading rule.
- **`通讯正常`:** `comm = 1`.
- **Any other text:** the values are kept, and the text is counted as `unknown_comm_status`.

**Problems are counted, not fatal.** One bad channel or signal never discards the rest of the
message. The counts appear in the ingester's statistics:
- `unmapped_field:<fieldName>`
- `unknown_code`
- `unknown_unit`
- `missing_value`
- `unmapped_signal`
- `unknown_device:<station>`: the station is not in `data/stations.json`.

## What the analysis can use

`data/stations.json` describes per station what its feed carries: `feed` (deviceCode →
fieldNames), `has_backup_power`, `reports_charging`, `reports_runtime` and `has_rain_gauge`.
The analysis skips what isn't monitored instead of reporting it as missing.

**Full stations:**
- **Available:** dose-rate rules, voltage thresholds, on-battery, voltage drop on mains.
- **Not in the feed:**
  - **Charging state.** Without it, a fall back to float voltage after a recharge looks like
    a drop. A drop therefore counts only if the voltage ends clearly below its usual level.
  - **Reference runtime.**
  - **Rainfall.** Rain correlation can't run at these stations.
- **Never used:** the rules for slow recharge and runtime drop.

**高温堆 and 华能 stations:**
- **Available:** the dose-rate rules on their single reading, and rain correlation where
  precipitation exists.
- **No backup power:** a `general` analysis covers the detector only. `backup_power` returns
  422 `no_backup_power`.

## When the feed grows

**A new station:**
1. Add it to `data/stations.json`: id, `signal_code`, `feed`, flags and thresholds. Until then
   the ingester counts `unknown_device:<station>` and logs it once.
2. Run `python scripts/init_db.py --only iotdb`.
3. Restart the ingester.

**A new field:**
- **Already mapped** (e.g. a future `charge_status` or `runtime_hours`): add the mapping to
  `channels` in `data/mqtt/ghmes.json`, and set `reports_charging` / `reports_runtime` on the
  stations that send it.
- **Otherwise:** it is counted as `unmapped_field:<fieldName>` and logged once with its label
  and unit.

**Check a capture without storing anything:**

```bash
python scripts/ingest_mqtt.py --file <capture>.jsonl --dry-run
```

## Watermark

The feed has no `source_sequence`, so the consumption watermark is the newest `dataTime`
consumed, in epoch milliseconds. It never moves backwards: replays and late messages leave it
unchanged. The heartbeat doesn't move it.

The main server's `mqtt_watermark` in `POST /internal/v1/maintenance/analyses` or
`POST /internal/v1/maintenance/batches` can be either:
- the same epoch-ms number; or
- an ISO time with a time zone, e.g. its `data_cutoff`.

## To confirm with the main server

1. **Status codes.** The sample shows only 0 and the text `正常`. The assumed meanings are in
   `ghmes.json` (`_codes`); raw codes of power, samplers and `conn_way` are also stored.
   - `total_status` and `gamma_status`: 0–4 = normal / level-1 alarm / level-2 alarm / fault /
     offline.
   - `power_status`: 0 = mains, 1 = battery.
   - `cabin_door`: 0 = closed, 1 = open.
2. **Unit of `gamma_avg` on `gwd` and `hnDCS`.** The unit is empty; μGy/h is assumed. If it is
   nGy/h, set `"default_unit": "nGy/h"` there: otherwise every reading would exceed the
   thresholds by a factor of 1000.
3. **Precipitation (华能DCS) and the weather tower's rainfall.**
   - Are they per sample, per hour or cumulative? The rain rule assumes mm per sample.
   - Can the tower's rainfall stand in for the six full stations, which have none?
4. **Charging state and reference runtime for the full stations.** Two rules need them.
5. **Timing.** Confirmed: the device samples every **60 s**, while `ghmes/signal` republishes the
   same snapshot every **3 s**. The ingester stores one sample per 60 s bucket and skips
   identical message payloads.
6. **Units of the weather tower and the station wind channels.** None are given.
7. **`ghmes/device/%s`, `ghmes/alarm`, `ghmes/connection/changed`.** Samples would let them
   be used, e.g. alarms as an extra finding.
