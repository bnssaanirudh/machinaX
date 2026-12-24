"""Optional background draining of durable hydraulic windows."""

from __future__ import annotations

import argparse
import logging
import time
from collections import Counter
from typing import Any

from machinasense.serving.platform_api import create_platform_app_from_env
from machinasense.storage.repository import PlatformRepository

log = logging.getLogger(__name__)


def drain(app: Any, *, retention_days: int = 0) -> dict[str, int]:
    """One fair sweep. Only expire inactive partial windows when explicitly enabled."""
    repo = app.state.repo
    sqlite = isinstance(repo, PlatformRepository)
    connection = repo.conn if sqlite else repo._get_conn()
    counts: Counter[str] = Counter()
    cursor = ("", "")
    while True:
        query = """SELECT DISTINCT tenant_id, asset_id FROM pending_stream_events
            WHERE (tenant_id,asset_id) > (?,?) ORDER BY tenant_id,asset_id LIMIT 64"""
        with connection.cursor() if not sqlite else _sqlite_cursor(connection) as cur:
            cur.execute(query if sqlite else query.replace("?", "%s"), cursor)
            rows = [(r[0], r[1]) for r in cur.fetchall()]
        if not sqlite:
            connection.commit()
        if not rows:
            return dict(counts)
        cursor = rows[-1]
        for tenant, asset in rows:
            try:
                result = app.state.pipeline.run_buffered_cycle(
                    tenant_id=tenant,
                    asset_id=asset,
                    sample_id=f"worker-{time.time_ns()}",
                    require_full_duration=True,
                    compute_attribution=False,
                )
                status = result["status"]
                counts[status] += 1
                if retention_days > 0 and status in {
                    "INSUFFICIENT_WINDOW",
                    "INCOMPLETE_CYCLE_DURATION",
                }:
                    # Recheck the full group at delete time. Never age out a complete
                    # 60s span, raw telemetry, outbox identities or diagnostic records.
                    cutoff = time.time() - retention_days * 86400
                    stamp = (
                        "json_extract(payload_json,'$.ingest_time_s')"
                        if sqlite
                        else "CAST(payload_json->>'ingest_time_s' AS DOUBLE PRECISION)"
                    )
                    sql = f"""DELETE FROM pending_stream_events WHERE tenant_id=? AND asset_id=?
                        AND (tenant_id,asset_id) IN (
                          SELECT tenant_id,asset_id FROM pending_stream_events WHERE tenant_id=? AND asset_id=?
                          GROUP BY tenant_id,asset_id HAVING MAX(device_time_s)-MIN(device_time_s)<59.999
                          AND MAX({stamp})<? AND COUNT({stamp})=COUNT(*))"""
                    with connection.cursor() if not sqlite else _sqlite_cursor(connection) as cur:
                        cur.execute(
                            sql if sqlite else sql.replace("?", "%s"),
                            (tenant, asset, tenant, asset, cutoff),
                        )
                        counts["EXPIRED_STAGING_ROWS"] += cur.rowcount
                    connection.commit()
            except Exception:
                connection.rollback()
                counts["FAILED"] += 1
                log.exception("Stream processing failed. Pending data will be retried.")


def _sqlite_cursor(connection: Any) -> Any:
    from contextlib import closing

    return closing(connection.cursor())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--retention-days", type=int, default=0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.interval < 1 or args.retention_days < 0:
        parser.error("Use a positive interval and nonnegative retention.")
    app = create_platform_app_from_env()
    try:
        while True:
            result = drain(app, retention_days=args.retention_days)
            print(result, flush=True)
            if args.once:
                raise SystemExit(int(bool(result.get("FAILED"))))
            time.sleep(args.interval)
    finally:
        app.state.repo.close()


if __name__ == "__main__":
    main()
