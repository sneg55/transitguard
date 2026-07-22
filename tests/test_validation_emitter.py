"""Compliance emitter: verify the two badge assertions carry the right pass/fail
result, and that tags/properties go through PATCH (never a full-aspect replace
that would clobber the ingest-time customProperties)."""

from datahub.emitter.mce_builder import make_assertion_urn
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
    AssertionInfoClass,
    AssertionRunEventClass,
    DatasetPropertiesClass,
    GlobalTagsClass,
)
from src.features.validation.compliance import Compliance
from src.features.validation.emitter import build_compliance_mcps

NOW = 1704067200000

CLEAN = Compliance("OK", "clean", "0", validation_pass=True, freshness_pass=True)
FAILS = Compliance("AT RISK", "fails-validation", "24", validation_pass=False, freshness_pass=True)


def _run_events(mcps):
    return [
        m.aspect
        for m in mcps
        if isinstance(m, MetadataChangeProposalWrapper)
        and isinstance(m.aspect, AssertionRunEventClass)
    ]


def test_two_assertions_with_results():
    mcps = build_compliance_mcps("arvin", "stop_times", CLEAN, NOW)
    infos = [
        m.aspect
        for m in mcps
        if isinstance(m, MetadataChangeProposalWrapper) and isinstance(m.aspect, AssertionInfoClass)
    ]
    runs = _run_events(mcps)
    assert len(infos) == 2
    assert len(runs) == 2
    # assertions link to the dataset via the custom sub-aspect
    for info in infos:
        assert "gtfs,arvin.stop_times" in info.customAssertion.entity
    # clean feed: both badges pass
    assert {r.result.type for r in runs} == {"SUCCESS"}


def test_failing_validation_badge_is_failure():
    mcps = build_compliance_mcps("clallam", "stop_times", FAILS, NOW)
    val_urn = make_assertion_urn("gtfs-validation-clallam.stop_times")
    fresh_urn = make_assertion_urn("gtfs-freshness-clallam.stop_times")
    by_urn = {m.entityUrn: m.aspect for m in _mcp_wrappers(mcps)}
    # validation fails, freshness passes
    assert by_urn_result(mcps, val_urn) == "FAILURE"
    assert by_urn_result(mcps, fresh_urn) == "SUCCESS"
    assert val_urn in by_urn


def test_tags_and_props_use_patch_not_full_replace():
    mcps = build_compliance_mcps("clallam", "stop_times", FAILS, NOW)
    # No full DatasetProperties / GlobalTags aspect (those would wipe ingest data).
    for m in mcps:
        if isinstance(m, MetadataChangeProposalWrapper):
            assert not isinstance(m.aspect, DatasetPropertiesClass | GlobalTagsClass)
    # There is at least one PATCH change for the dataset.
    assert any(getattr(m, "changeType", None) == "PATCH" for m in mcps)


def _mcp_wrappers(mcps):
    return [m for m in mcps if isinstance(m, MetadataChangeProposalWrapper)]


def by_urn_result(mcps, aurn) -> str:
    for r in _run_events(mcps):
        if r.assertionUrn == aurn:
            return r.result.type
    raise AssertionError(f"no run event for {aurn}")
