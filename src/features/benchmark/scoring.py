"""Score an agent verdict against a question's ground truth. Each ground-truth
key contributes one boolean check; the score is the fraction correct. A missing
verdict (the agent produced none) or an "unknown" where a definite value was
needed scores those checks as wrong -- which is exactly how the blind baseline
should fail the impact and compliance buckets.

Note there is deliberately no "affected list is empty" check: the blind agent
returns an empty list when it simply does not know, so a *verified* no-downstream
question is scored on breaks_ntd_export=false (a definite answer) instead."""

# Scalar verdict fields checked for exact equality when present in ground truth.
_SCALAR_KEYS = (
    "feed_is_valid",
    "feed_is_current",
    "breaks_ntd_export",
    "ntd_certification",
    "safe_to_ship",
)


def checks(verdict: dict[str, object] | None, ground_truth: dict[str, object]) -> list[bool]:
    """Per-field boolean checks of a verdict against ground truth. affected_contains
    matches the exact dataset-name segment of a urn (`,<name>,PROD)`), so a
    fabricated suffixed name like `...mart_departures-copy` does not earn credit."""
    verdict = verdict or {}
    result: list[bool] = []
    if "affected_contains" in ground_truth:
        joined = " ".join(str(a) for a in (verdict.get("affected_datasets") or []))
        result += [f",{sub},PROD)" in joined for sub in ground_truth["affected_contains"]]
    for key in _SCALAR_KEYS:
        if key in ground_truth:
            result.append(verdict.get(key) == ground_truth[key])
    return result


def score_verdict(verdict: dict[str, object] | None, ground_truth: dict[str, object]) -> float:
    """Fraction of ground-truth checks the verdict gets right (0.0-1.0)."""
    field_checks = checks(verdict, ground_truth)
    if not field_checks:
        return 0.0
    return sum(field_checks) / len(field_checks)
