"""Emitter tests over a tiny synthetic GTFS feed: parsing, dataset/schema shape,
and the column-level foreign-key lineage that the impact agent depends on."""

import json
import zipfile
from pathlib import Path

import pytest
from datahub.emitter.mce_builder import make_dataset_urn, make_schema_field_urn
from datahub.ingestion.sink.file import write_metadata_file
from datahub.metadata.schema_classes import (
    DataPlatformInfoClass,
    DatasetPropertiesClass,
    SchemaMetadataClass,
    UpstreamLineageClass,
)
from src.features.gtfs_connector.emitter import build_mcps, parse_feed

FEED_FILES = {
    "agency.txt": "agency_id,agency_name\nA,Test Agency\n",
    "routes.txt": "route_id,agency_id,route_short_name\nR1,A,1\nR2,A,2\n",
    "trips.txt": "trip_id,route_id,service_id\nT1,R1,S1\nT2,R2,S1\n",
    "stops.txt": ("stop_id,stop_name,stop_lat,stop_lon\nST1,Stop 1,1.0,2.0\nST2,Stop 2,3.0,4.0\n"),
    "stop_times.txt": (
        "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
        "T1,ST1,1,08:00:00,08:00:00\nT1,ST2,2,08:05:00,08:05:00\n"
        "T2,ST1,1,09:00:00,09:00:00\n"
    ),
    "calendar.txt": "service_id,monday,start_date,end_date\nS1,1,20260101,20261231\n",
}


def _urn(name: str) -> str:
    return make_dataset_urn("gtfs", f"test.{name}")


@pytest.fixture
def tables(tmp_path: Path):
    zip_path = tmp_path / "feed.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        for name, content in FEED_FILES.items():
            z.writestr(name, content)
    return parse_feed(zip_path)


def test_parse_feed(tables):
    assert set(tables) == {
        "agency",
        "routes",
        "trips",
        "stops",
        "stop_times",
        "calendar",
    }
    assert tables["stops"].fields == ["stop_id", "stop_name", "stop_lat", "stop_lon"]
    assert tables["stop_times"].rows == 3
    assert tables["routes"].rows == 2


def test_platform_and_per_table_aspects(tables):
    mcps = build_mcps("test", tables)
    assert any(isinstance(m.aspect, DataPlatformInfoClass) for m in mcps)
    schemas = [m for m in mcps if isinstance(m.aspect, SchemaMetadataClass)]
    props = [m for m in mcps if isinstance(m.aspect, DatasetPropertiesClass)]
    assert len(schemas) == len(tables)
    assert len(props) == len(tables)
    stops_schema = next(m for m in schemas if m.entityUrn == _urn("stops"))
    lat = next(f for f in stops_schema.aspect.fields if f.fieldPath == "stop_lat")
    assert lat.nativeDataType == "number"
    name = next(f for f in stops_schema.aspect.fields if f.fieldPath == "stop_name")
    assert name.nativeDataType == "string"


def test_column_level_fk_lineage(tables):
    mcps = build_mcps("test", tables)
    lineage = {m.entityUrn: m.aspect for m in mcps if isinstance(m.aspect, UpstreamLineageClass)}
    # stop_times references both trips and stops
    st = lineage[_urn("stop_times")]
    assert {u.dataset for u in st.upstreams} >= {_urn("stops"), _urn("trips")}
    pairs = {(fg.upstreams[0], fg.downstreams[0]) for fg in st.fineGrainedLineages}
    assert (
        make_schema_field_urn(_urn("stops"), "stop_id"),
        make_schema_field_urn(_urn("stop_times"), "stop_id"),
    ) in pairs
    assert (
        make_schema_field_urn(_urn("trips"), "trip_id"),
        make_schema_field_urn(_urn("stop_times"), "trip_id"),
    ) in pairs
    # trips references routes and calendar (service_id)
    tr = lineage[_urn("trips")]
    assert {u.dataset for u in tr.upstreams} >= {_urn("routes"), _urn("calendar")}


def test_write_metadata_file_roundtrip(tables, tmp_path: Path):
    mcps = build_mcps("test", tables)
    out = tmp_path / "out.json"
    write_metadata_file(out, mcps)
    data = json.loads(out.read_text())
    assert isinstance(data, list)
    assert len(data) == len(mcps)
