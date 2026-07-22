"""Run the change-impact agent: Claude Code headless (`claude -p`), grounded by
the DataHub MCP server, over a proposed change to a GTFS feed.

    uv run python -m src.entrypoints.impact_agent \
        --feed-id clallam --change "rename column stop_id in stop_times"

Add --blind (with --zip) for the isolated raw-feed-only baseline (no DataHub
context) used by the benchmark. Requires the `claude` CLI (authenticated) and,
for grounded runs, a running DataHub GMS.

Both modes run in a throwaway temp directory so the agent cannot read this repo
(CLAUDE.md, docs, source) -- the ONLY difference between grounded and blind is
whether the DataHub MCP tools are available. That keeps the benchmark honest.
"""

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.features.gtfs_connector.emitter import parse_feed
from src.features.gtfs_connector.ingest import validate_feed_id
from src.features.impact_agent.prompt import DATAHUB_TOOLS, build_prompt
from src.features.validation.validate import service_end_date

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_CONFIG = REPO_ROOT / ".mcp.json"

# The six base GTFS files a fixed-route feed must ship (calendar_dates satisfies calendar).
BASE_GTFS_FILES = ("agency", "stops", "routes", "trips", "stop_times", "calendar")

_JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
_VERDICT_KEYS = {
    "feed_is_valid",
    "feed_is_current",
    "affected_datasets",
    "breaks_ntd_export",
    "ntd_certification",
    "safe_to_ship",
    "summary",
}


def _claude_bin() -> str:
    claude = shutil.which("claude")
    if claude is None:
        raise FileNotFoundError("claude CLI not found on PATH")
    return claude


def extract_structured(result_text: str) -> dict[str, object] | None:
    """Pull the final fenced ```json verdict out of the agent's reply. Returns
    None if there is no block, it is not valid JSON, or it is missing required
    keys (so a prose-only or malformed answer is not mistaken for a verdict)."""
    matches = _JSON_BLOCK.findall(result_text or "")
    if not matches:
        return None
    try:
        verdict = json.loads(matches[-1])
    except json.JSONDecodeError:
        return None
    if not isinstance(verdict, dict) or not _VERDICT_KEYS.issubset(verdict):
        return None
    return verdict


def feed_summary(zip_path: Path) -> str:
    """Render the raw feed (files, latest service date, tables/columns/rows) as
    text for the blind baseline. This is what an analyst has from the feed alone,
    without a catalog: enough to judge structure and freshness, but no lineage or
    computed compliance."""
    tables = parse_feed(zip_path)
    present = set(tables)
    missing = [
        f
        for f in BASE_GTFS_FILES
        if f not in present and not (f == "calendar" and "calendar_dates" in present)
    ]
    end = service_end_date(zip_path)
    files_line = "Base GTFS files present: " + ", ".join(sorted(present & set(BASE_GTFS_FILES)))
    files_line += f" (MISSING required: {', '.join(missing)})" if missing else " (all present)"
    lines = [
        files_line,
        f"Latest service date in the feed (from calendar): {end or 'unknown'}",
        "Tables (rows | columns):",
        *(f"- {name}: {ft.rows} rows | {', '.join(ft.fields)}" for name, ft in tables.items()),
    ]
    return "\n".join(lines)


def run_agent(
    feed_id: str,
    change: str,
    *,
    grounded: bool = True,
    feed_zip: Path | None = None,
    model: str | None = None,
    timeout: int = 300,
) -> dict[str, object]:
    """Invoke `claude -p` in an isolated temp dir and return the parsed, validated
    JSON envelope. In blind mode, feed_zip supplies the raw schema."""
    validate_feed_id(feed_id)
    feed_schema = feed_summary(feed_zip) if (not grounded and feed_zip) else ""
    prompt = build_prompt(feed_id, change, grounded=grounded, feed_schema=feed_schema)

    cmd = [_claude_bin(), "-p", prompt, "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    if grounded:
        cmd += [
            "--mcp-config",
            str(MCP_CONFIG),
            "--strict-mcp-config",
            "--allowed-tools",
            *DATAHUB_TOOLS,
        ]
    else:
        # No MCP servers, and block the tools that could reach the GMS or the repo
        # (the temp-dir cwd already hides repo files). The blind agent reasons from
        # the prompt's raw schema alone -- the honest tools-minus-context baseline.
        cmd += [
            "--strict-mcp-config",
            "--disallowed-tools",
            "Bash",
            "WebFetch",
            "WebSearch",
            "Task",
        ]

    with tempfile.TemporaryDirectory() as workdir:
        proc = subprocess.run(  # noqa: S603 - our own fixed invocation of the claude CLI
            cmd, capture_output=True, text=True, timeout=timeout, check=False, cwd=workdir
        )
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p failed (rc={proc.returncode}): {proc.stderr[-500:]}")
    try:
        env = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"claude -p returned non-JSON output: {proc.stdout[:300]}") from exc
    if not isinstance(env, dict) or env.get("is_error") or not isinstance(env.get("result"), str):
        raise RuntimeError(f"claude -p returned an error envelope: {str(env)[:300]}")
    return env


def main() -> None:
    ap = argparse.ArgumentParser(description="Change-impact agent over a GTFS feed.")
    ap.add_argument("--feed-id", required=True)
    ap.add_argument("--change", required=True, help="the proposed change or event")
    ap.add_argument(
        "--blind", action="store_true", help="isolated raw-feed-only baseline (no DataHub)"
    )
    ap.add_argument("--zip", type=Path, help="feed zip for the blind baseline's raw schema")
    ap.add_argument("--model", help="override the claude model")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument(
        "--structured", action="store_true", help="print only the extracted JSON verdict"
    )
    args = ap.parse_args()

    env = run_agent(
        args.feed_id,
        args.change,
        grounded=not args.blind,
        feed_zip=args.zip,
        model=args.model,
        timeout=args.timeout,
    )
    result = str(env.get("result", ""))
    structured = extract_structured(result)

    if args.structured:
        print(json.dumps(structured or {}, indent=2))
        return
    print(result)
    print(
        f"\n[grounded={not args.blind} turns={env.get('num_turns')} "
        f"duration_ms={env.get('duration_ms')} verdict={'ok' if structured else 'MISSING'}]"
    )


if __name__ == "__main__":
    main()
