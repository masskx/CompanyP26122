#!/usr/bin/env python
"""Precompute the daily predictive-maintenance batch into openGauss.

  python scripts/analyze_batch.py                       # previous natural day
  python scripts/analyze_batch.py --date 2026-12-02
  python scripts/analyze_batch.py --window-start 2026-12-02T00:00:00+08:00 \
      --window-end 2026-12-03T00:00:00+08:00
  python scripts/analyze_batch.py --wait-watermark 120  # wait for the MQTT watermark
  python scripts/analyze_batch.py --site AS01           # one station (debugging)
  python scripts/analyze_batch.py --json                # print the batch record

Designed for a systemd timer at 00:05-00:15; the HTTP trigger is
POST /internal/v1/maintenance/batches. Exit code 1 when the batch is failed.
"""

import asyncio
import sys
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import _common

from app.deps import build_resources
from app.ingestion.pipeline import run
from app.maintenance.batch import BatchService, previous_day_window
from app.maintenance.battery import BatteryAnalyst


async def wait_watermark(r, target_ms: int, seconds: float) -> int | None:
    deadline = time.monotonic() + seconds
    watermark = None
    while True:
        watermark = await r.station_data.watermark()
        if watermark is not None and watermark >= target_ms:
            return watermark
        if time.monotonic() >= deadline:
            return watermark
        await asyncio.sleep(5)


async def go(args, s) -> int:
    if bool(args.window_start) != bool(args.window_end):
        sys.exit("--window-start and --window-end must be used together")
    if args.window_start is not None:
        start, end = args.window_start, args.window_end
    else:
        day = None if args.date in (None, "", "yesterday") else date.fromisoformat(args.date)
        start, end = previous_day_window(ZoneInfo(s.analysis_timezone), day)
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        sys.exit("window times must include a time zone and start < end")

    r = build_resources(s)
    try:
        target_ms = int(end.timestamp() * 1000)
        watermark = await wait_watermark(r, target_ms, args.wait_watermark) \
            if args.wait_watermark > 0 else await r.station_data.watermark()
        if watermark is None or watermark < target_ms:
            print(f"[WARN] MQTT watermark {watermark} is behind window end {target_ms}; "
                  "the batch will record what is stored", file=sys.stderr)
        llm = getattr(r.maintenance.narrator, "llm", None)
        service = BatchService(s, r.stations, r.timeseries, r.maintenance_cache,
                               r.maintenance.catalog,
                               battery_analyst=BatteryAnalyst(llm)
                               if llm is not None else None,
                               narrator=r.maintenance.narrator)
        batch = await service.run_window(
            start, end, data_cutoff=end,
            mqtt_watermark=str(watermark) if watermark is not None else None,
            versions=r.maintenance.versions.model_dump(mode="json"), site_id=args.site,
            force=args.force)
        if args.json:
            print(batch.model_dump_json(indent=2))
        else:
            print(f"batch {batch.batch_id}: {batch.status} "
                  f"({batch.window_start.isoformat()}..{batch.window_end.isoformat()}) "
                  f"events={len(batch.events)}")
            if batch.error:
                print(f"  error: {batch.error}")
            for ev in batch.events:
                print(f"  {ev.site_id:6} {ev.equipment_id:16} {ev.health_level:10} "
                      f"{ev.start_time.isoformat()}..{ev.end_time.isoformat()} "
                      f"{ev.result.get('status', '')}")
        return 1 if batch.status == "failed" else 0
    finally:
        await r.close()


def main() -> None:
    p = _common.parser(__doc__)
    p.add_argument("--date", default="yesterday",
                   help="natural day (YYYY-MM-DD) or 'yesterday' (default)")
    p.add_argument("--window-start", type=datetime.fromisoformat)
    p.add_argument("--window-end", type=datetime.fromisoformat)
    p.add_argument("--wait-watermark", type=float, default=0,
                   help="wait up to N seconds for the MQTT watermark to reach the window end")
    p.add_argument("--site", help="one station id (debugging)")
    p.add_argument("--force", action="store_true",
                   help="recompute a batch that is already ready/partial (late data)")
    p.add_argument("--json", action="store_true", help="print the batch record")
    args = p.parse_args()
    s = _common.settings(args)
    sys.exit(run(go(args, s)))


if __name__ == "__main__":
    main()
