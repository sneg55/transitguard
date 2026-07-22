"""Build the derived warehouse chain for one feed and emit its lineage to DataHub.

Runs: load feed into DuckDB -> dbt run (real transforms) -> introspect model
schemas -> emit derived datasets, column-level lineage connected to the gtfs
platform, and the departures dashboard.

    uv run python -m src.entrypoints.build_derived_chain \
        --feed-id arvin --zip scratch/feeds/arvin.zip --gms http://localhost:8090
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import duckdb
from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.ingestion.sink.file import write_metadata_file
from src.features.derived_chain.emitter import build_derived_mcps
from src.features.derived_chain.loader import load_feed_to_duckdb
from src.features.derived_chain.models import MODELS
from src.features.gtfs_connector.ingest import download_feed, validate_feed_id

# Anchor to the repo root (src/entrypoints/<this>.py) so the dbt project and the
# download cache resolve regardless of the process working directory.
REPO_ROOT = Path(__file__).resolve().parents[2]
WAREHOUSE = REPO_ROOT / "warehouse"


def _run_dbt(db_path: Path) -> None:
    dbt_bin = Path(sys.executable).parent / "dbt"
    env = {**os.environ, "TG_DUCKDB_PATH": str(db_path)}
    subprocess.run(  # noqa: S603 - fixed argv, our own dbt project
        [
            str(dbt_bin),
            "run",
            "--project-dir",
            str(WAREHOUSE),
            "--profiles-dir",
            str(WAREHOUSE),
        ],
        check=True,
        env=env,
    )


def _model_schemas(db_path: Path) -> dict[str, list[tuple[str, str]]]:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        schemas: dict[str, list[tuple[str, str]]] = {}
        for model in MODELS:
            rows = con.execute(f"DESCRIBE {model.name}").fetchall()
            schemas[model.name] = [(r[0], r[1]) for r in rows]
        return schemas
    finally:
        con.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Build + emit the derived chain for a feed.")
    ap.add_argument("--feed-id", required=True)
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
        zip_path = download_feed(args.url, REPO_ROOT / "scratch" / "feeds" / f"{args.feed_id}.zip")

    db_path = (WAREHOUSE / f"{args.feed_id}.duckdb").resolve()
    loaded = load_feed_to_duckdb(zip_path, db_path)
    print(f"loaded raw tables: {loaded}")
    _run_dbt(db_path)
    schemas = _model_schemas(db_path)
    mcps = build_derived_mcps(args.feed_id, schemas)

    print(f"built {len(mcps)} derived-chain records for {len(MODELS)} models")
    for model in MODELS:
        print(f"  {model.name:18s} cols={len(schemas.get(model.name, []))}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        write_metadata_file(args.out, mcps)
        print(f"wrote {args.out}")
    if args.gms:
        emitter = DataHubRestEmitter(gms_server=args.gms, token=args.token)
        for mcp in mcps:
            emitter.emit(mcp)
        emitter.flush()
        print(f"emitted {len(mcps)} records to {args.gms}")


if __name__ == "__main__":
    main()
