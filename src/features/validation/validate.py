"""Canonical GTFS validation via MobilityData's gtfs-validator jar.

The subprocess invocation, report parsing, and service-date extraction are
adapted from Veodyn's scripts/feed-gap/validate.py, disclosed as pre-existing
work per the hackathon rules. The validator itself is MobilityData's
gtfs-validator (Apache-2.0); provide the jar at vendor/gtfs-validator-cli.jar or
via the GTFS_VALIDATOR_JAR env var."""

import csv
import datetime
import io
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_JAR = REPO_ROOT / "vendor" / "gtfs-validator-cli.jar"


def find_java() -> str:
    env = os.environ.get("JAVA")
    if env:
        return env
    for cand in ("/opt/homebrew/opt/openjdk/bin/java", "/usr/local/opt/openjdk/bin/java"):
        if Path(cand).exists():
            return cand
    return shutil.which("java") or "java"


def find_validator_jar() -> Path:
    env = os.environ.get("GTFS_VALIDATOR_JAR")
    jar = Path(env) if env else DEFAULT_JAR
    if not jar.exists():
        raise FileNotFoundError(
            f"gtfs-validator jar not found at {jar}. "
            "Set GTFS_VALIDATOR_JAR or place it at vendor/gtfs-validator-cli.jar."
        )
    return jar


def service_end_date(zip_path: Path) -> str | None:
    """Latest service date ('YYYYMMDD') from calendar/calendar_dates, or None."""
    maxd: str | None = None
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = {n.lower(): n for n in z.namelist()}
            if "calendar.txt" in names:
                with z.open(names["calendar.txt"]) as fh:
                    for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                        d = (row.get("end_date") or "").strip()
                        if len(d) == 8 and d.isdigit():
                            maxd = d if maxd is None else max(maxd, d)
            if "calendar_dates.txt" in names:
                with z.open(names["calendar_dates.txt"]) as fh:
                    for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                        if (row.get("exception_type") or "").strip() == "1":
                            d = (row.get("date") or "").strip()
                            if len(d) == 8 and d.isdigit():
                                maxd = d if maxd is None else max(maxd, d)
    except (zipfile.BadZipFile, KeyError, OSError):
        return None
    return maxd


def run_validator(zip_path: Path, out_dir: Path) -> tuple[int, int, list[str]] | None:
    """Run gtfs-validator; return (errors, warnings, error_codes) or None on any
    failure. A stale report from a prior run is removed first, a non-zero exit is
    treated as a failed run, and a missing/malformed report yields None -- so a
    crashed validator can never be read as a clean pass."""
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / "report.json"
    report.unlink(missing_ok=True)
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, our own validator jar
            [
                find_java(),
                "-jar",
                str(find_validator_jar()),
                "-i",
                str(zip_path),
                "-o",
                str(out_dir),
                "-c",
                "US",
            ],
            capture_output=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0 or not report.exists():
        return None
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, ValueError):
        return None
    errors = warnings = 0
    codes: list[str] = []
    for notice in data.get("notices", []) if isinstance(data, dict) else []:
        if not isinstance(notice, dict):
            continue
        count = notice.get("totalNotices", 0)
        count = count if isinstance(count, int) else 0
        if notice.get("severity") == "ERROR":
            errors += count
            codes.append(notice.get("code"))
        elif notice.get("severity") == "WARNING":
            warnings += count
    return errors, warnings, codes


def feed_timezone(zip_path: Path) -> str | None:
    """The feed's agency_timezone (first agency row), or None."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = {n.lower(): n for n in z.namelist()}
            if "agency.txt" not in names:
                return None
            with z.open(names["agency.txt"]) as fh:
                for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                    return (row.get("agency_timezone") or "").strip() or None
    except (zipfile.BadZipFile, KeyError, OSError):
        return None
    return None


def feed_today(zip_path: Path) -> str:
    """Today's date ('YYYYMMDD') in the feed's agency timezone, UTC as fallback.
    Freshness must be judged in the agency's local time, not UTC."""
    tz: datetime.tzinfo = datetime.UTC
    tzname = feed_timezone(zip_path)
    if tzname:
        try:
            tz = ZoneInfo(tzname)
        except (ZoneInfoNotFoundError, ValueError):
            tz = datetime.UTC
    return datetime.datetime.now(tz).strftime("%Y%m%d")


def validate_feed(zip_path: Path, out_dir: Path, today: str | None = None) -> dict[str, object]:
    """Validate one feed zip. Returns a posture dict with error counts, freshness,
    and the derived fails_validation / is_stale booleans. is_stale is tri-state:
    None when the feed has no readable service end date."""
    today = today or feed_today(zip_path)
    end = service_end_date(zip_path)
    is_stale = None if end is None else end < today
    result = run_validator(zip_path, out_dir)
    if result is None:
        return {
            "validated": False,
            "total_error": None,
            "total_warning": None,
            "error_codes": [],
            "service_end_date": end,
            "fails_validation": None,
            "is_stale": is_stale,
        }
    errors, warnings, codes = result
    return {
        "validated": True,
        "total_error": errors,
        "total_warning": warnings,
        "error_codes": codes,
        "service_end_date": end,
        "fails_validation": errors > 0,
        "is_stale": is_stale,
    }
