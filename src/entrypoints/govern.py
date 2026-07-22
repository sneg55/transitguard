"""Governed write-back (spec 5.5): record a confirmed impact-agent finding back
into DataHub, gated by a human confirm step.

    # from a saved verdict (e.g. the impact agent's --structured output)
    uv run python -m src.entrypoints.govern --feed-id clallam --table stop_times \
        --change "rename column stop_id in stop_times" \
        --verdict-file verdict.json --gms http://localhost:8090

    # or run the grounded agent first, then offer to write back
    uv run python -m src.entrypoints.govern --feed-id clallam --table stop_times \
        --change "rename column stop_id in stop_times" --run-agent --gms http://localhost:8090

The write is emitted only after an interactive [y/N] confirm (--yes to skip in
scripts). --dry-run writes the metadata to a file instead of GMS. --resolve
reverses a previously written record.
"""

import argparse
import json
import re
import time
from pathlib import Path

from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.ingestion.sink.file import write_metadata_file
from src.entrypoints.impact_agent import extract_structured, run_agent
from src.features.gtfs_connector.ingest import validate_feed_id
from src.features.writeback.governance import (
    PENDING_TAG,
    build_resolution_mcps,
    build_writeback_mcps,
    governable,
)

# Fields the write-back reads out of a verdict; a --verdict-file must carry them.
_REQUIRED = ("safe_to_ship", "affected_datasets", "summary", "ntd_certification")
_TABLE_RE = re.compile(r"^[a-z0-9_]+$")


def validate_table(table: str) -> None:
    if not _TABLE_RE.match(table or ""):
        raise ValueError(f"invalid table {table!r} (expected a GTFS table name like stop_times)")


def load_verdict(path: Path) -> dict:
    verdict = json.loads(path.read_text())
    if not isinstance(verdict, dict) or not all(k in verdict for k in _REQUIRED):
        raise ValueError(f"{path} is not a verdict (needs {', '.join(_REQUIRED)})")
    return verdict


def confirmed(assume_yes: bool, reader=input) -> bool:
    """Human confirm gate. --yes bypasses it for scripted use; otherwise only an
    explicit y/yes proceeds (anything else, including empty, aborts)."""
    if assume_yes:
        return True
    try:
        answer = reader("Emit this governance record to DataHub? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def _resolve_verdict(args: argparse.Namespace) -> dict | None:
    if args.verdict_file:
        return load_verdict(args.verdict_file)
    if args.run_agent:
        env = run_agent(args.feed_id, args.change, grounded=True, model=args.model)
        verdict = extract_structured(str(env.get("result", "")))
        if verdict is None:
            raise RuntimeError("grounded agent returned no structured verdict")
        return verdict
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Governed write-back of an impact finding.")
    ap.add_argument("--feed-id", required=True)
    ap.add_argument("--table", required=True, help="the GTFS table being changed, e.g. stop_times")
    ap.add_argument("--change", required=True, help="the proposed change, in words")
    ap.add_argument("--verdict-file", type=Path, help="a saved impact-agent verdict (JSON)")
    ap.add_argument(
        "--run-agent", action="store_true", help="run the grounded agent to get a verdict"
    )
    ap.add_argument("--resolve", action="store_true", help="reverse a prior governance record")
    ap.add_argument("--gms", help="GMS URL to emit to, e.g. http://localhost:8090")
    ap.add_argument("--token", help="DataHub access token for --gms")
    ap.add_argument("--yes", action="store_true", help="skip the confirm prompt (scripts/CI)")
    ap.add_argument("--dry-run", action="store_true", help="write metadata to a file, not GMS")
    ap.add_argument("--out", type=Path, help="dry-run output path")
    ap.add_argument("--model", help="override the claude model for --run-agent")
    args = ap.parse_args()

    validate_feed_id(args.feed_id)
    validate_table(args.table)
    verdict = _resolve_verdict(args)
    now_ms = int(time.time() * 1000)

    if args.resolve:
        # Resolution must clear the SAME downstream datasets the write-back tagged,
        # or their pending tags are orphaned. Require the original finding so the
        # reversal is symmetric (pass back the same --verdict-file used to write).
        if verdict is None:
            ap.error(
                "--resolve needs the original finding to clear its downstream tags: "
                "pass the same --verdict-file (or --run-agent)"
            )
        affected = list(verdict.get("affected_datasets", []))
        mcps = build_resolution_mcps(args.feed_id, args.table, affected, args.change, now_ms)
        action = (
            f"RESOLVE: clear '{PENDING_TAG}' + pending_change_* on {args.feed_id}.{args.table} "
            f"and {sum(1 for u in affected if isinstance(u, str))} affected"
        )
    else:
        if verdict is None:
            ap.error("provide --verdict-file or --run-agent (or use --resolve)")
        if not governable(verdict):
            print(
                f"nothing to govern: safe_to_ship={verdict.get('safe_to_ship')!r} "
                "(a governance record is only written for a confirmed not-safe-to-ship finding)"
            )
            return
        mcps = build_writeback_mcps(args.feed_id, args.table, args.change, verdict, now_ms)
        affected = [u for u in verdict.get("affected_datasets", []) if isinstance(u, str)]
        action = (
            f"WRITE-BACK: tag '{PENDING_TAG}' on {args.feed_id}.{args.table} + "
            f"{len(affected)} affected, FAIL the safe-to-ship assertion, record the finding"
        )

    print(action)
    print(f"  {len(mcps)} metadata records for change: {args.change}")

    emitting = bool(args.gms) and not args.dry_run
    if emitting:
        if not confirmed(args.yes):
            print("aborted: no record emitted.")
            return
        emitter = DataHubRestEmitter(gms_server=args.gms, token=args.token)
        for mcp in mcps:
            emitter.emit(mcp)
        emitter.flush()
        print(f"emitted {len(mcps)} records to {args.gms}")
        return

    out = args.out or Path("scratch/governance") / f"{args.feed_id}.{args.table}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_metadata_file(out, mcps)
    print(f"dry run: wrote {len(mcps)} records to {out} (no GMS write)")


if __name__ == "__main__":
    main()
