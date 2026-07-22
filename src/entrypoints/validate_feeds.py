"""Validate the demo feeds and emit compliance (assertions + tags + properties)
onto their DataHub datasets.

Runs the canonical gtfs-validator per feed, maps posture to NTD compliance, and
writes two badge assertions (validation, freshness) plus tags/properties on every
table of the feed.

    uv run python -m src.entrypoints.validate_feeds --gms http://localhost:8090
"""

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.ingestion.sink.file import write_metadata_file
from src.features.gtfs_connector.emitter import parse_feed
from src.features.gtfs_connector.ingest import download_feed, validate_feed_id
from src.features.validation.compliance import compliance_from_posture
from src.features.validation.emitter import build_compliance_mcps
from src.features.validation.validate import validate_feed

DEFAULT_MANIFEST = Path("data/feeds.json")


def main() -> None:
    ap = argparse.ArgumentParser(description="Validate feeds and emit compliance.")
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--gms", help="GMS URL to emit to, e.g. http://localhost:8090")
    ap.add_argument("--token", help="DataHub access token for --gms")
    ap.add_argument("--out-dir", type=Path, help="write per-feed metadata JSON here")
    ap.add_argument("--today", help="override 'today' as YYYYMMDD (freshness check)")
    args = ap.parse_args()

    feeds = json.loads(args.manifest.read_text())["feeds"]
    emitter = DataHubRestEmitter(gms_server=args.gms, token=args.token) if args.gms else None
    print(f"validating {len(feeds)} feeds from {args.manifest}")

    failed: list[str] = []
    unvalidated: list[str] = []
    for idx, feed in enumerate(feeds):
        fid = f"entry-{idx}"
        try:
            if not isinstance(feed, dict):
                raise TypeError("manifest entry is not an object")
            fid = feed.get("feed_id") or fid
            validate_feed_id(fid)
            zip_path = download_feed(feed["url"], Path("scratch/feeds") / f"{fid}.zip")
            with tempfile.TemporaryDirectory() as td:
                posture = validate_feed(zip_path, Path(td), today=args.today)
            compliance = compliance_from_posture(posture)
            tables = parse_feed(zip_path)
            now_ms = int(time.time() * 1000)

            mcps = []
            for table in tables:
                mcps.extend(build_compliance_mcps(fid, table, compliance, now_ms))
            if emitter is not None:
                for mcp in mcps:
                    emitter.emit(mcp)
            if args.out_dir:
                args.out_dir.mkdir(parents=True, exist_ok=True)
                write_metadata_file(args.out_dir / f"{fid}.compliance.json", mcps)

            note = "" if posture["validated"] else "  [validator did not run]"
            if not posture["validated"]:
                unvalidated.append(fid)
            print(
                f"  {fid:12s} ntd={compliance.ntd_certification:8s} "
                f"status='{compliance.feed_status}' errors={posture['total_error']} "
                f"end={posture['service_end_date']} "
                f"({len(tables)} tables, {len(mcps)} records){note}"
            )
        except Exception as exc:  # noqa: BLE001 - report per-feed, keep going
            failed.append(str(fid))
            print(f"  FAIL {fid!s:12} {type(exc).__name__}: {exc}")

    if emitter is not None:
        emitter.flush()
    print(
        f"done: {len(feeds) - len(failed)} ok, {len(failed)} failed, {len(unvalidated)} unvalidated"
    )
    if failed or unvalidated:
        sys.exit(1)


if __name__ == "__main__":
    main()
