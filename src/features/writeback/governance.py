"""Turn a confirmed impact-agent finding into a DataHub governance record (spec 5.5).

On a not-safe-to-ship verdict, this builds MetadataChangeProposals that:
  1. tag the changed source table and every affected downstream dataset with
     `pending-breaking-change`,
  2. write the finding as `pending_change_*` custom properties on the source
     (the OSS-native stand-in for a Cloud `save_document` incident), and
  3. emit a FAIL custom assertion on the source ("this change is not safe to
     ship") that renders as a red badge.

Everything here is pure: it does no I/O and never talks to DataHub. The
entrypoint gates emission behind a human confirm step (a governance write is a
human decision, not something the agent does autonomously). `build_resolution_mcps`
reverses a record once the change is withdrawn or fixed.

Tags and properties go through DatasetPatchBuilder (PATCH = merge) so records
written by ingestion / validation are never clobbered."""

import re

from datahub.emitter.mce_builder import (
    make_assertion_source,
    make_assertion_urn,
    make_dataset_urn,
    make_tag_urn,
)
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
    AssertionInfoClass,
    AssertionResultClass,
    AssertionResultTypeClass,
    AssertionRunEventClass,
    AssertionRunStatusClass,
    AssertionTypeClass,
    CustomAssertionInfoClass,
    TagAssociationClass,
)
from datahub.specific.dataset import DatasetPatchBuilder

PENDING_TAG = "pending-breaking-change"
SOURCE_PLATFORM = "gtfs"
CUSTOM_ASSERTION_TYPE = "PENDING_BREAKING_CHANGE"

_MAX_REASON = 500
# The custom-property keys this layer owns, so a resolution removes exactly the
# keys it wrote and nothing else.
_PENDING_KEYS = (
    "pending_change",
    "pending_change_safe_to_ship",
    "pending_change_ntd_certification",
    "pending_change_breaks_ntd_export",
    "pending_change_affected",
    "pending_change_reason",
)
_URN_NAME = re.compile(r"^urn:li:dataset:\(urn:li:dataPlatform:[^,]+,([^,]+),[^,]+\)$")


def source_urn(feed_id: str, table: str) -> str:
    return make_dataset_urn(SOURCE_PLATFORM, f"{feed_id}.{table}")


def governable(verdict: object) -> bool:
    """A verdict is worth governing only when the agent is confident the change
    is NOT safe to ship. 'unknown', True, or a missing key is not a confirmed
    breaking finding, so a blind/uncertain agent never triggers a write-back."""
    return isinstance(verdict, dict) and verdict.get("safe_to_ship") is False


def _is_dataset_urn(urn: object) -> bool:
    """A fully-structured dataset URN. affected_datasets comes from the agent's
    output, so a startswith check is not enough: a malformed string like
    'urn:li:dataset:garbage' must not become a patch target (it would fail
    mid-emit after earlier records already landed)."""
    return isinstance(urn, str) and _URN_NAME.match(urn) is not None


def _short(urn: str) -> str:
    m = _URN_NAME.match(urn)
    return m.group(1) if m else urn


def _dataset_targets(source: str, verdict: dict) -> list[str]:
    """The source table plus every affected dataset URN from the verdict, keeping
    only well-formed dataset URNs (dashboards / malformed strings can't be patched
    by DatasetPatchBuilder), deduplicated with the source first and downstream
    order preserved."""
    affected = verdict.get("affected_datasets")
    candidates = [source]
    if isinstance(affected, list):
        candidates += [u for u in affected if _is_dataset_urn(u)]
    seen: set[str] = set()
    out: list[str] = []
    for urn in candidates:
        if urn not in seen:
            seen.add(urn)
            out.append(urn)
    return out


def _pending_properties(change: str, verdict: dict) -> dict[str, str]:
    affected = [_short(u) for u in (verdict.get("affected_datasets") or []) if _is_dataset_urn(u)]
    reason = str(verdict.get("summary") or "")[:_MAX_REASON]
    return {
        "pending_change": change,
        "pending_change_safe_to_ship": "false",
        "pending_change_ntd_certification": str(verdict.get("ntd_certification", "unknown")),
        "pending_change_breaks_ntd_export": str(verdict.get("breaks_ntd_export", "unknown")),
        "pending_change_affected": ", ".join(affected) if affected else "(none named)",
        "pending_change_reason": reason,
    }


def _assertion_mcps(
    feed_id: str, table: str, source: str, passed: bool, change: str, now_ms: int
) -> list[MetadataChangeProposalWrapper]:
    # feed_id (slug) and table (GTFS name) never contain '.', so the dotted key is
    # a collision-safe, re-runnable assertion id (a fresh run event drives the badge).
    aurn = make_assertion_urn(f"pending-change-{feed_id}.{table}")
    info = AssertionInfoClass(
        type=AssertionTypeClass.CUSTOM,
        description=f"Proposed change is safe to ship: {change}",
        customAssertion=CustomAssertionInfoClass(
            type=CUSTOM_ASSERTION_TYPE,
            entity=source,
            logic="impact-agent verdict: safe_to_ship == true",
        ),
        source=make_assertion_source(),
    )
    result = AssertionResultTypeClass.SUCCESS if passed else AssertionResultTypeClass.FAILURE
    run = AssertionRunEventClass(
        timestampMillis=now_ms,
        runId=f"m5-pending-{feed_id}.{table}-{now_ms}",
        asserteeUrn=source,
        status=AssertionRunStatusClass.COMPLETE,
        assertionUrn=aurn,
        result=AssertionResultClass(type=result),
    )
    return [
        MetadataChangeProposalWrapper(entityUrn=aurn, aspect=info),
        MetadataChangeProposalWrapper(entityUrn=aurn, aspect=run),
    ]


def build_writeback_mcps(
    feed_id: str, table: str, change: str, verdict: dict, now_ms: int
) -> list[MetadataChangeProposalWrapper]:
    """Governance record for a confirmed not-safe-to-ship finding: tag the source
    and affected datasets, write the finding as properties on the source, and fail
    the source's 'safe to ship' assertion. Raises if the verdict is not governable
    (so a caller cannot record a record for an unknown/safe verdict)."""
    if not governable(verdict):
        raise ValueError("verdict is not governable (safe_to_ship is not false)")
    source = source_urn(feed_id, table)
    targets = _dataset_targets(source, verdict)
    properties = _pending_properties(change, verdict)

    mcps: list[MetadataChangeProposalWrapper] = []
    for urn in targets:
        patch = DatasetPatchBuilder(urn)
        patch.add_tag(TagAssociationClass(tag=make_tag_urn(PENDING_TAG)))
        if urn == source:
            for key, value in properties.items():
                patch.add_custom_property(key, value)
        mcps.extend(patch.build())
    mcps += _assertion_mcps(feed_id, table, source, passed=False, change=change, now_ms=now_ms)
    return mcps


def build_resolution_mcps(
    feed_id: str, table: str, affected_datasets: list[str], change: str, now_ms: int
) -> list[MetadataChangeProposalWrapper]:
    """Reverse a governance record: drop the pending tag from the source + affected
    datasets, clear the source's pending_change_* properties, and pass the source's
    'safe to ship' assertion (badge back to green)."""
    source = source_urn(feed_id, table)
    targets = _dataset_targets(source, {"affected_datasets": affected_datasets})

    mcps: list[MetadataChangeProposalWrapper] = []
    for urn in targets:
        patch = DatasetPatchBuilder(urn)
        patch.remove_tag(make_tag_urn(PENDING_TAG))
        if urn == source:
            for key in _PENDING_KEYS:
                patch.remove_custom_property(key)
        mcps.extend(patch.build())
    mcps += _assertion_mcps(feed_id, table, source, passed=True, change=change, now_ms=now_ms)
    return mcps
