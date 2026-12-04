#!/usr/bin/env python
"""Replay deterministic maintenance scenarios through a real IoTDB test root.

The root must end with `_test` (default root.mes_test) so the cleanup cannot touch the
production root.mes. It writes a small H1/H2 + mains-loss scenario, runs the real
BatchService, prints the events, then deletes the test root unless --keep is given.

    python scripts/scenario_iotdb.py --env-file .env
    python scripts/scenario_iotdb.py --env-file .env --keep
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import _common

from app.db.maintenance_cache import MemoryMaintenanceCache
from app.maintenance.actions import ActionCatalog
from app.maintenance.batch import BatchService
from app.maintenance.detect import H1, H2
from app.stations.store import StationStore, load_file
from app.timeseries.iotdb import IoTDB, Measurement

START = datetime(2026, 12, 2, tzinfo=UTC)
END = START + timedelta(days=1)
T = START + timedelta(hours=3)


def measurements() -> list[Measurement]:
    out: list[Measurement] = []
    t = START
    while t < END:
        status = H1 if T <= t <= T + timedelta(minutes=2) else 0
        if T + timedelta(minutes=7) <= t <= T + timedelta(minutes=9):
            status = H2
        out += [Measurement("AS01", "AS01-DET-01", "status", t, float(status)),
                Measurement("AS01", "AS01-DET-01", "dose_rate", t, 0.1),
                Measurement("AS01", "AS01-DET-01", "comm", t, 1.0)]
        in_loss = T <= t <= T + timedelta(minutes=10)
        out += [Measurement("AS02", "AS02-BAT-01", "ac_power", t, 0.0 if in_loss else 1.0),
                Measurement("AS02", "AS02-BAT-01", "battery_voltage", t,
                            11.8 if in_loss else 12.5)]
        t += timedelta(seconds=60)
    return out


async def main(args, s) -> int:
    root = s.iotdb_root
    if not root.endswith("_test"):
        sys.exit(f"refusing to touch {root!r}: the root must end with _test")
    db = IoTDB(s)
    try:
        await db.purge()
        data = measurements()
        series = sorted({(m.site, m.device_id, m.metric) for m in data})
        await db.ensure_schema(series)
        await db.write(data)
        print(f"wrote {len(data)} points / {len(series)} series to {root}")

        stations = load_file(Path(s.stations_file))
        selected = [st for st in stations if st.station_id in ("AS01", "AS02")]
        service = BatchService(s, StationStore(selected), db, MemoryMaintenanceCache(),
                               ActionCatalog.load(Path(s.maintenance_action_catalog_path)))
        batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                         versions={"test": 1})
        print(f"batch={batch.batch_id} status={batch.status} events={len(batch.events)}")
        for event in batch.events:
            print(f"  {event.event_id} {event.result.get('status')} {event.health_level} "
                  f"{event.start_time.isoformat()} -> {event.end_time.isoformat()}")
        assert batch.status == "ready", batch.error
        assert len(batch.events) == 2, [(e.site_id, e.risk_type) for e in batch.events]
        return 0
    finally:
        if getattr(args, "keep", False):
            print(f"kept {root} for inspection")
        else:
            try:
                await db.purge()
                print(f"deleted {root}")
            except Exception as exc:
                print(f"cleanup failed: {exc}", file=sys.stderr)
        await db.close()


if __name__ == "__main__":
    parser = _common.parser(__doc__)
    parser.add_argument("--root", default="root.mes_test")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    settings = _common.settings(args).model_copy(update={"iotdb_root": args.root})
    raise SystemExit(asyncio.run(main(args, settings)))
