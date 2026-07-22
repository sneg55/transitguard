"""Load a parsed GTFS feed's tables into a DuckDB database as raw_* tables, so
the dbt-duckdb project (warehouse/) can transform them. Real data in, real
transforms out; the lineage is emitted separately by derived_chain.emitter."""

import tempfile
import zipfile
from pathlib import Path

import duckdb

# The raw GTFS tables the warehouse models read from.
RAW_TABLES: tuple[str, ...] = ("stops", "stop_times", "trips", "routes", "calendar")

# Reject a single member that decompresses beyond this (zip-bomb guard).
MAX_MEMBER_BYTES = 1024 * 1024 * 1024  # 1 GiB


def load_feed_to_duckdb(
    zip_path: Path, db_path: Path, tables: tuple[str, ...] = RAW_TABLES
) -> list[str]:
    """Load each present GTFS table from zip_path into db_path as `raw_<table>`
    (all columns as VARCHAR; staging models cast). Returns the tables loaded.

    Every controlled raw_* table is dropped first, so a feed that no longer
    ships a table cannot silently join against stale data from a prior build."""
    if not set(tables) <= set(RAW_TABLES):
        raise ValueError(f"tables must be a subset of {RAW_TABLES}, got {tables}")
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    loaded: list[str] = []
    try:
        for table in RAW_TABLES:
            con.execute(f"DROP TABLE IF EXISTS raw_{table}")
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(zip_path) as z:
            members = {
                Path(info.filename).stem: info
                for info in z.infolist()
                if info.filename.lower().endswith(".txt")
            }
            for table in tables:
                info = members.get(table)
                if info is None:
                    continue
                if info.file_size > MAX_MEMBER_BYTES:
                    raise ValueError(
                        f"{table}.txt decompresses to {info.file_size} bytes, over the cap"
                    )
                csv_path = Path(td) / f"{table}.csv"
                csv_path.write_bytes(z.read(info))
                # table name is from the controlled RAW_TABLES tuple; path is bound.
                con.execute(
                    f"CREATE OR REPLACE TABLE raw_{table} AS "  # noqa: S608
                    "SELECT * FROM read_csv(?, all_varchar=true, header=true, sample_size=-1)",
                    [str(csv_path)],
                )
                loaded.append(table)
    finally:
        con.close()
    return loaded
