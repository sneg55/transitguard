"""Orchestration shared by the single- and batch-feed entrypoints: download a
GTFS zip, build its DataHub metadata, and write it to a file and/or emit it to a
running GMS."""

import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.ingestion.sink.file import write_metadata_file
from src.features.gtfs_connector.emitter import build_mcps, parse_feed

FEED_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
MAX_FEED_BYTES = 512 * 1024 * 1024  # safety cap on a single downloaded feed


def validate_feed_id(feed_id: str) -> str:
    """Reject feed ids that are not simple slugs; feed_id builds file paths, so a
    value like '../../x' must not be allowed to escape the target directory."""
    if not FEED_ID_RE.match(feed_id):
        raise ValueError(
            f"invalid feed_id {feed_id!r}: expected a slug matching {FEED_ID_RE.pattern}"
        )
    return feed_id


def download_feed(url: str, dest: Path) -> Path:
    """Download a GTFS zip to dest and return the path. Restricts the URL to
    http(s), caps the size, verifies the content is actually a zip, and writes
    atomically so a bad response cannot clobber a previously-good cached feed.

    Note: this allowlists the scheme but does not block private/loopback hosts;
    treat manifests as trusted input (SSRF hardening is a follow-up for a fully
    untrusted deployment)."""
    scheme = urlparse(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"refusing non-http(s) feed URL scheme: {scheme!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "transitguard/0.1"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
        data = resp.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError(f"feed exceeds the {MAX_FEED_BYTES}-byte cap")
    if data[:2] != b"PK":
        raise ValueError("downloaded content is not a zip (missing PK magic)")
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def ingest_one(
    feed_id: str,
    zip_path: Path,
    *,
    gms: str | None = None,
    token: str | None = None,
    out: Path | None = None,
    feed_props: dict[str, str] | None = None,
) -> dict[str, object]:
    """Parse one feed zip, build its metadata, and write/emit it. Returns a
    summary dict (feed_id, table and record counts). Raises on an invalid feed_id
    or a zip that contains no GTFS tables."""
    validate_feed_id(feed_id)
    tables = parse_feed(zip_path)
    if not tables:
        raise ValueError(f"no GTFS .txt tables found in {zip_path}")

    props = dict(feed_props or {})
    props.setdefault("source_zip", str(zip_path))
    mcps = build_mcps(feed_id, tables, feed_props=props)

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        write_metadata_file(out, mcps)
    if gms is not None:
        emitter = DataHubRestEmitter(gms_server=gms, token=token)
        for mcp in mcps:
            emitter.emit(mcp)
        emitter.flush()

    return {
        "feed_id": feed_id,
        "tables": len(tables),
        "records": len(mcps),
        "table_rows": {name: ft.rows for name, ft in tables.items()},
    }
