"""Map raw validator posture to FTA/NTD compliance status.

Phrasing guardrail (docs/SOURCES-fta-mandate.md): findings are framed as "at risk
of NTD non-compliance / funding eligibility", never a dollar penalty. FTA enforces
by periodically checking that GTFS links are viable and current, not via fines."""

from dataclasses import dataclass

# The full set of compliance tags this layer manages, so a rerun can remove the
# ones that no longer apply (e.g. an at-risk feed that became clean) without
# touching tags owned by anyone else.
MANAGED_TAGS: frozenset[str] = frozenset(
    {
        "ntd-certified",
        "ntd-at-risk",
        "fails-validation",
        "stale",
        "freshness-unknown",
        "unvalidated",
    }
)


@dataclass(frozen=True)
class Compliance:
    ntd_certification: str  # "OK" | "AT RISK"
    feed_status: str  # e.g. "clean" | "fails-validation; stale" | "freshness-unknown"
    validator_errors: str  # count as string, or "unknown"
    validation_pass: bool | None  # assertion: validation errors == 0 (None = not run)
    freshness_pass: bool | None  # assertion: service date current (None = unknown)

    def as_properties(self) -> dict[str, str]:
        return {
            "ntd_certification": self.ntd_certification,
            "feed_status": self.feed_status,
            "validator_errors": self.validator_errors,
        }

    def tags(self) -> list[str]:
        """Tag slugs for the dataset. Certified only when both checks explicitly
        pass; otherwise ntd-at-risk plus a tag per failing/unknown check."""
        if self.ntd_certification == "OK":
            return ["ntd-certified"]
        return ["ntd-at-risk", *(s for s in self.feed_status.split("; ") if s != "clean")]


def compliance_from_posture(posture: dict[str, object]) -> Compliance:
    validated = bool(posture.get("validated"))
    fails = posture.get("fails_validation")
    stale = posture.get("is_stale")
    errors = posture.get("total_error")

    validation_pass = None if not validated else not fails
    freshness_pass = None if stale is None else not stale

    statuses: list[str] = []
    if validation_pass is False:
        statuses.append("fails-validation")
    elif validation_pass is None:
        statuses.append("unvalidated")
    if freshness_pass is False:
        statuses.append("stale")
    elif freshness_pass is None:
        statuses.append("freshness-unknown")
    feed_status = "; ".join(statuses) if statuses else "clean"

    # Certify only when both checks are explicitly True; any False or unknown
    # (None) leaves the feed at risk -- an unknown check is not a pass.
    certified = validation_pass is True and freshness_pass is True
    return Compliance(
        ntd_certification="OK" if certified else "AT RISK",
        feed_status=feed_status,
        validator_errors=str(errors) if errors is not None else "unknown",
        validation_pass=validation_pass,
        freshness_pass=freshness_pass,
    )
