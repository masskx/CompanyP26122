#!/usr/bin/env python
"""Backfill production IoTDB with realistic demo history without purging.

Default plan (matches the observed MQTT cadence in the recent window):
  - now-3y   .. now-30d : every hour, key maintenance metrics
  - now-30d  .. now-24h : every minute, key maintenance metrics
  - now-24h  .. now     : every 3 seconds, every metric (the real feed cadence)

It uses the station simulation profiles in data/stations.json and the same GhmesFormat
encoder/parser as the live ingester. Existing data is kept; overlapping timestamps are
overwritten by the generated values.
"""

import logging
import time
from datetime import UTC, datetime, timedelta

import _common

from app.ingestion.ghmes import GhmesFormat
from app.ingestion.pipeline import Pipeline, run
from app.ingestion.simulator import SimulatedSource
from app.stations.store import known_equipment, load_directory
from app.timeseries.iotdb import IoTDB

logger = logging.getLogger("backfill")

# Enough for the maintenance rules and charts without bloating the historical years.
KEY_METRICS = {
    "dose_rate", "dose_rate_avg", "status", "comm",
    "battery_voltage", "ac_power", "station_status", "rainfall",
}


class MetricFilter:
    """Keep the watermark plus the selected metrics; the pipeline still parses everything."""

    def __init__(self, writer, metrics: set[str]) -> None:
        self.writer, self.metrics = writer, metrics

    async def write(self, batch):
        keep = [m for m in batch if m.site == "_sys" or m.metric in self.metrics]
        if keep:
            await self.writer.write(keep)


async def phase(name: str, source: SimulatedSource, fmt, writer, known: set,
                watermark: int | None) -> dict:
    pipe = Pipeline(source, fmt, writer, known_devices=known, batch_size=5000,
                    flush_seconds=1.0, watermark=watermark)
    started = time.monotonic()
    await pipe.run()
    elapsed = time.monotonic() - started
    stats = pipe.stats.as_dict()
    print(f"[{name}] {elapsed:.1f}s {stats} watermark={pipe.watermark}", flush=True)
    return stats


async def go(args, s) -> int:
    stations, auxiliary = load_directory(s.stations_file)
    known = known_equipment(s.stations_file)
    fmt = GhmesFormat.from_file(s.ingest_ghmes_file, s.analysis_timezone, s.stations_file)
    db = IoTDB(s)
    try:
        existing = await db.latest("_sys", "ingest", "watermark")
        watermark = int(existing.value) if existing and existing.value is not None else None
        now = datetime.now(UTC)
        history_start = now - timedelta(days=args.history_days)
        month_start = now - timedelta(days=args.month_days)
        recent_start = now - timedelta(hours=args.recent_hours)
        phases = [
            ("history-3y-hourly", history_start, month_start, 3600, KEY_METRICS),
            ("month-30d-minute", month_start, recent_start, 60, KEY_METRICS),
            ("recent-24h-3s", recent_start, now, 3, None),
        ]
        if args.dry_run:
            for name, start, end, interval, metrics in phases:
                hours = (end - start).total_seconds() / 3600
                print(f"{name}: {start.isoformat()} .. {end.isoformat()} "
                      f"every {interval}s, metrics={'all' if metrics is None else 'key'} "
                      f"({hours:.1f}h)")
            return 0
        for name, start, end, interval, metrics in phases:
            if end <= start:
                continue
            print(f"[{name}] {start.isoformat()} .. {end.isoformat()} every {interval}s",
                  flush=True)
            sim_stations = [st.model_copy(update={"sampling_interval_s": interval})
                            for st in stations]
            source = SimulatedSource(
                sim_stations, timezone=s.analysis_timezone,
                backfill_hours=(end - start).total_seconds() / 3600, realtime=False,
                seed=s.simulator_seed, topic_prefix=s.ingest_topic_prefix, fmt=fmt,
                auxiliary=auxiliary, clock=lambda end=end: end)
            writer = MetricFilter(db, metrics) if metrics else db
            await phase(name, source, fmt, writer, known, watermark)
            latest = await db.latest("_sys", "ingest", "watermark")
            if latest and latest.value is not None:
                watermark = max(watermark or 0, int(latest.value))
        print("done", flush=True)
        return 0
    finally:
        await db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = _common.parser(__doc__)
    p.add_argument("--history-days", type=int, default=1095)
    p.add_argument("--month-days", type=int, default=30)
    p.add_argument("--recent-hours", type=int, default=24)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    s = _common.settings(args)
    raise SystemExit(run(go(args, s)))


if __name__ == "__main__":
    main()
