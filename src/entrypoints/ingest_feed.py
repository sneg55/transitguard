"""Ingest one GTFS feed into DataHub. Emits metadata to a file by default (the
proven, server-free path) and optionally to a running GMS.

Run from the repo root, e.g.:
    uv run python -m src.entrypoints.ingest_feed \
        --feed-id arvin --zip scratch/feeds/arvin.zip --out scratch/arvin.mcp.json
    uv run python -m src.entrypoints.ingest_feed \
        --feed-id arvin --zip scratch/feeds/arvin.zip --gms http://localhost:8090
"""

import argparse
from pathlib import Path

from src.features.gtfs_connector.ingest import download_feed, ingest_one, validate_feed_id


def main() -> None:
    ap = argparse.ArgumentParser(description="Ingest a GTFS feed into DataHub.")
    ap.add_argument("--feed-id", required=True, help="short slug, e.g. arvin")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--zip", type=Path, help="path to a local GTFS zip")
    src.add_argument("--url", help="URL of a GTFS zip to download")
    ap.add_argument("--out", type=Path, help="write metadata to this JSON file")
    ap.add_argument("--gms", help="GMS URL to emit to, e.g. http://localhost:8090")
    ap.add_argument("--token", help="DataHub access token for --gms")
    args = ap.parse_args()

    validate_feed_id(args.feed_id)
    zip_path = args.zip
    if args.url:
        zip_path = download_feed(args.url, Path("scratch/feeds") / f"{args.feed_id}.zip")

    summary = ingest_one(args.feed_id, zip_path, gms=args.gms, token=args.token, out=args.out)
    print(f"parsed {summary['tables']} tables, built {summary['records']} records")
    for name, rows in summary["table_rows"].items():
        print(f"  {name:18s} rows={rows}")
    if args.out:
        print(f"wrote {args.out}")
    if args.gms:
        print(f"emitted {summary['records']} records to {args.gms}")


if __name__ == "__main__":
    main()
