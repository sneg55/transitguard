"""validate.py behaviors that don't need the jar: service-date extraction,
timezone lookup, and the tri-state staleness / run-failure handling (via a
monkeypatched validator)."""

import zipfile
from pathlib import Path

from src.features.validation import validate as V


def _zip(tmp_path: Path, files: dict[str, str]) -> Path:
    path = tmp_path / "feed.zip"
    with zipfile.ZipFile(path, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return path


def test_service_end_date_takes_the_max(tmp_path: Path):
    p = _zip(
        tmp_path,
        {
            "calendar.txt": "service_id,start_date,end_date\nA,20260101,20261231\nB,20260101,20270601\n",
        },
    )
    assert V.service_end_date(p) == "20270601"


def test_service_end_date_none_when_absent(tmp_path: Path):
    p = _zip(tmp_path, {"stops.txt": "stop_id\nS1\n"})
    assert V.service_end_date(p) is None


def test_feed_timezone_from_agency(tmp_path: Path):
    p = _zip(
        tmp_path,
        {
            "agency.txt": "agency_id,agency_name,agency_timezone\nA,Test,America/Los_Angeles\n",
        },
    )
    assert V.feed_timezone(p) == "America/Los_Angeles"


def test_stale_is_none_when_no_service_date(tmp_path: Path, monkeypatch):
    p = _zip(
        tmp_path,
        {
            "stops.txt": "stop_id\nS1\n",
            "agency.txt": "agency_id,agency_timezone\nA,America/New_York\n",
        },
    )
    monkeypatch.setattr(V, "run_validator", lambda _zip, _out: (0, 0, []))
    posture = V.validate_feed(p, tmp_path / "out")
    assert posture["validated"] is True
    assert posture["is_stale"] is None  # unknown, not "fresh"


def test_stale_still_computed_when_validation_fails(tmp_path: Path, monkeypatch):
    # An expired service date must still register as stale even if the validator
    # crashed (returns None) -- the known freshness signal is not discarded.
    p = _zip(
        tmp_path,
        {
            "calendar.txt": "service_id,start_date,end_date\nA,20200101,20200601\n",
        },
    )
    monkeypatch.setattr(V, "run_validator", lambda _zip, _out: None)
    posture = V.validate_feed(p, tmp_path / "out")
    assert posture["validated"] is False
    assert posture["is_stale"] is True
