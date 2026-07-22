"""ingest_one over a synthetic feed: file-target roundtrip and feed_props
propagation. No network or GMS involved."""

import json
import zipfile
from pathlib import Path

import pytest
from src.features.gtfs_connector.ingest import (
    download_feed,
    ingest_one,
    validate_feed_id,
)

FEED_FILES = {
    "agency.txt": "agency_id,agency_name\nA,Test Agency\n",
    "stops.txt": "stop_id,stop_name\nS1,One\n",
    "routes.txt": "route_id,agency_id\nR1,A\n",
    "trips.txt": "trip_id,route_id,service_id\nT1,R1,SV1\n",
    "stop_times.txt": "trip_id,stop_id,stop_sequence\nT1,S1,1\n",
    "calendar.txt": "service_id,monday,start_date,end_date\nSV1,1,20260101,20261231\n",
}


def _make_feed(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, content in FEED_FILES.items():
            z.writestr(name, content)


def test_ingest_one_to_file(tmp_path: Path):
    zip_path = tmp_path / "feed.zip"
    _make_feed(zip_path)
    out = tmp_path / "out.json"
    summary = ingest_one(
        "test",
        zip_path,
        out=out,
        feed_props={"ntd_id": "12345", "agency": "Test Agency"},
    )
    assert summary["feed_id"] == "test"
    assert summary["tables"] == len(FEED_FILES)
    data = json.loads(out.read_text())
    assert len(data) == summary["records"]
    # feed_props land in datasetProperties customProperties
    blob = out.read_text()
    assert "12345" in blob
    assert "Test Agency" in blob


def test_ingest_one_rejects_empty_feed(tmp_path: Path):
    # A valid zip with no GTFS .txt tables must not be reported as a success.
    zip_path = tmp_path / "empty.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("readme.md", "not a gtfs feed\n")
    with pytest.raises(ValueError, match="no GTFS"):
        ingest_one("test", zip_path, out=tmp_path / "out.json")


@pytest.mark.parametrize("bad", ["../../etc", "a b", "Feed", "", "a/b"])
def test_validate_feed_id_rejects_unsafe(bad: str):
    with pytest.raises(ValueError, match="invalid feed_id"):
        validate_feed_id(bad)


@pytest.mark.parametrize("good", ["arvin", "kiryasjoel", "feed-1", "a_b_2"])
def test_validate_feed_id_accepts_slugs(good: str):
    assert validate_feed_id(good) == good


def test_download_feed_rejects_non_http(tmp_path: Path):
    # Scheme is checked before any network access, so file:// never opens.
    with pytest.raises(ValueError, match="non-http"):
        download_feed("file:///etc/passwd", tmp_path / "x.zip")
