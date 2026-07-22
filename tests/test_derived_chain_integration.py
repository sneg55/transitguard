"""Integration test for the derived chain: actually runs loader -> dbt run ->
introspection on a tiny synthetic feed, then checks the declared lineage in
models.py against the columns the SQL really produces. This is what catches
declared-vs-computed drift (e.g. an edge on a column the SQL never outputs)."""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import duckdb
import pytest
from src.features.derived_chain.emitter import build_derived_mcps
from src.features.derived_chain.loader import load_feed_to_duckdb
from src.features.derived_chain.models import MODELS

REPO_ROOT = Path(__file__).resolve().parent.parent
WAREHOUSE = REPO_ROOT / "warehouse"
DBT_BIN = Path(sys.executable).parent / "dbt"

TINY_FEED = {
    "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\nS1,One,1.0,2.0\nS2,Two,3.0,4.0\n",
    "stop_times.txt": (
        "trip_id,stop_id,stop_sequence,departure_time\nT1,S1,1,08:00:00\nT1,S2,2,08:05:00\n"
    ),
    "trips.txt": "trip_id,route_id,service_id\nT1,R1,SV1\n",
    "routes.txt": "route_id,route_short_name,route_long_name\nR1,1,Main St\n",
    "calendar.txt": "service_id,start_date,end_date,monday\nSV1,20260101,20261231,1\n",
}


@pytest.mark.skipif(not DBT_BIN.exists(), reason="dbt not installed")
def test_derived_chain_runs_and_lineage_matches_sql(tmp_path: Path):
    zip_path = tmp_path / "feed.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        for name, content in TINY_FEED.items():
            z.writestr(name, content)

    db_path = tmp_path / "tg.duckdb"
    load_feed_to_duckdb(zip_path, db_path)

    env = {**os.environ, "TG_DUCKDB_PATH": str(db_path)}
    result = subprocess.run(  # noqa: S603 - fixed argv, our own dbt project
        [
            str(DBT_BIN),
            "run",
            "--project-dir",
            str(WAREHOUSE),
            "--profiles-dir",
            str(WAREHOUSE),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        schemas = {
            m.name: [(r[0], r[1]) for r in con.execute(f"DESCRIBE {m.name}").fetchall()]
            for m in MODELS
        }
    finally:
        con.close()

    # Every declared lineage edge must land on a column the SQL actually outputs.
    for model in MODELS:
        real_cols = {name for name, _ in schemas[model.name]}
        declared = {e.out_col for e in model.edges}
        assert declared <= real_cols, (
            f"{model.name}: declared edges {declared - real_cols} are not real columns"
        )

    # The export's aggregate really materializes.
    assert "departure_count" in {name for name, _ in schemas["ntd_stop_export"]}

    # The emitter builds cleanly from the real introspected schemas.
    mcps = build_derived_mcps("tiny", schemas)
    assert len(mcps) > len(MODELS)
