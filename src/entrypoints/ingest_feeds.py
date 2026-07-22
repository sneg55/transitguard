"""Batch-ingest the demo fixture feeds listed in data/feeds.json into DataHub.

Run from the repo root, e.g.:
    uv run python -m src.entrypoints.ingest_feeds --gms http://localhost:8090
    uv run python -m src.entrypoints.ingest_feeds --out-dir scratch/mcp

Exits nonzero if any feed fails, so it can gate automation.
"""

import argparse
import json
import sys
from pathlib import Path

from src.features.gtfs_connector.ingest import download_feed, ingest_one, validate_feed_id

DEFAULT_MANIFEST = Path("data/feeds.json")


def main() -> None:
    ap = argparse.ArgumentParser(description="Batch-ingest GTFS demo feeds.")
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--gms", help="GMS URL to emit to, e.g. http://localhost:8090")
    ap.add_argument("--token", help="DataHub access token for --gms")
    ap.add_argument("--out-dir", type=Path, help="write per-feed metadata JSON here")
    args = ap.parse_args()

    feeds = json.loads(args.manifest.read_text())["feeds"]
    print(f"ingesting {len(feeds)} feeds from {args.manifest}")

    ok, failed = 0, []
    for idx, feed in enumerate(feeds):
        # Read id inside the guard so a malformed entry is reported, not fatal.
        fid = feed.get("feed_id") or f"entry-{idx}"
        try:
            validate_feed_id(fid)
            zip_path = download_feed(feed["url"], Path("scratch/feeds") / f"{fid}.zip")
            out = (args.out_dir / f"{fid}.mcp.json") if args.out_dir else None
            props = {
                "ntd_id": feed.get("ntd_id", ""),
                "agency": feed.get("agency", ""),
                "expected_posture": feed.get("expected_posture", ""),
                "source_url": feed.get("url", ""),
            }
            summary = ingest_one(
                fid, zip_path, gms=args.gms, token=args.token, out=out, feed_props=props
            )
            print(
                f"  ok  {fid:12s} ntd={feed.get('ntd_id', ''):>6} "
                f"tables={summary['tables']:2d} records={summary['records']}"
            )
            ok += 1
        except Exception as exc:  # noqa: BLE001 - report per-feed, keep going
            failed.append(fid)
            print(f"  FAIL {fid:12s} {type(exc).__name__}: {exc}")

    print(f"done: {ok} ok, {len(failed)} failed" + (f" ({failed})" if failed else ""))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
