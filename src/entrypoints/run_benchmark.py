"""Run the context-moat benchmark: each question in data/benchmark_questions.json
is answered twice -- grounded (DataHub MCP tools) and blind (raw feed summary
only) -- scored against ground truth, and reported per bucket. The headline is the
downstream_impact delta, where the DataHub context is load-bearing.

    uv run python -m src.entrypoints.run_benchmark

Only the expensive agent verdict is cached (scratch/benchmark_results.json) so an
interrupted run resumes; scoring is always recomputed from the cached verdict
against current ground truth. Writes scratch/benchmark_report.md.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from src.entrypoints.impact_agent import extract_structured, run_agent
from src.features.benchmark.scoring import score_verdict

REPO_ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = REPO_ROOT / "data" / "benchmark_questions.json"
FEEDS_DIR = REPO_ROOT / "scratch" / "feeds"
CACHE = REPO_ROOT / "scratch" / "benchmark_results.json"
REPORT = REPO_ROOT / "scratch" / "benchmark_report.md"


def _load_cache() -> dict[str, dict]:
    """Load the verdict cache, tolerating a corrupt/partial file (start fresh)."""
    if not CACHE.exists():
        return {}
    try:
        data = json.loads(CACHE.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_cache(cache: dict) -> None:
    """Write atomically so an interruption can't corrupt completed runs."""
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, indent=2))
    tmp.replace(CACHE)


def _get_verdict(question: dict, *, grounded: bool, cache: dict, timeout: int) -> dict | None:
    """Return the agent's verdict for one (question, mode), reusing the cached
    verdict only when it was produced for the same change text. The score is NOT
    cached -- callers rescore against current ground truth."""
    key = f"{question['id']}:{'grounded' if grounded else 'blind'}"
    cached = cache.get(key)
    if (
        cached
        and "verdict" in cached
        and cached.get("change", question["change"]) == question["change"]
    ):
        return cached["verdict"]
    feed_zip = None if grounded else FEEDS_DIR / f"{question['feed_id']}.zip"
    env = run_agent(
        question["feed_id"],
        question["change"],
        grounded=grounded,
        feed_zip=feed_zip,
        timeout=timeout,
    )
    verdict = extract_structured(str(env.get("result", "")))
    cache[key] = {"change": question["change"], "verdict": verdict}
    _save_cache(cache)
    return verdict


def _report(rows: list[dict]) -> str:
    by_bucket: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_bucket[row["bucket"]].append(row)

    lines = ["# TransitGuard context-moat benchmark\n"]
    lines.append("| bucket | n | grounded | blind | delta |")
    lines.append("|---|---|---|---|---|")
    order = ["spec_validity", "freshness", "downstream_impact", "compliance_consequence"]
    for bucket in [*order, *(b for b in by_bucket if b not in order)]:
        group = by_bucket.get(bucket)
        if not group:
            continue
        g = sum(r["grounded"] for r in group) / len(group)
        b = sum(r["blind"] for r in group) / len(group)
        lines.append(f"| {bucket} | {len(group)} | {g:.2f} | {b:.2f} | {g - b:+.2f} |")
    overall_g = sum(r["grounded"] for r in rows) / len(rows)
    overall_b = sum(r["blind"] for r in rows) / len(rows)
    lines.append(
        f"| **overall** | {len(rows)} | {overall_g:.2f} | {overall_b:.2f} | {overall_g - overall_b:+.2f} |"
    )
    lines.append(
        "\nScores are the fraction of ground-truth checks each mode got right. "
        "Blind = same agent with the DataHub graph removed (raw feed summary only)."
    )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the context-moat benchmark.")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--only", help="run only questions in this bucket")
    args = ap.parse_args()

    questions = json.loads(QUESTIONS.read_text())["questions"]
    ids = [q["id"] for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate question ids in {QUESTIONS.name}: {ids}")
    if args.only:
        questions = [q for q in questions if q["bucket"] == args.only]
    cache = _load_cache()
    rows: list[dict] = []
    for question in questions:
        gt = question["ground_truth"]
        # Reuse the cached verdict but always rescore against current ground truth.
        g_score = score_verdict(
            _get_verdict(question, grounded=True, cache=cache, timeout=args.timeout), gt
        )
        b_score = score_verdict(
            _get_verdict(question, grounded=False, cache=cache, timeout=args.timeout), gt
        )
        rows.append({"bucket": question["bucket"], "grounded": g_score, "blind": b_score})
        print(
            f"  {question['id']:26s} [{question['bucket']:22s}] "
            f"grounded={g_score:.2f} blind={b_score:.2f}"
        )

    report = _report(rows)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(report + "\n")
    print("\n" + report)
    print(f"\nwrote {REPORT}")


if __name__ == "__main__":
    main()
