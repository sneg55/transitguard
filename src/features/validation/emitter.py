"""Emit compliance into DataHub for a feed's datasets: two custom assertions per
dataset (validation, freshness) each with a real pass/fail run event that renders
as a green/red badge, plus ntd_certification / feed_status tags and properties.

Tags and properties go through DatasetPatchBuilder (PATCH = merge) so the
ingest-time customProperties from gtfs_connector.emitter are never clobbered."""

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
from src.features.validation.compliance import MANAGED_TAGS, Compliance

PLATFORM = "gtfs"


def gtfs_dataset_urn(feed_id: str, table: str) -> str:
    return make_dataset_urn(PLATFORM, f"{feed_id}.{table}")


def _result_type(passed: bool | None) -> str:
    if passed is True:
        return AssertionResultTypeClass.SUCCESS
    if passed is False:
        return AssertionResultTypeClass.FAILURE
    return AssertionResultTypeClass.ERROR


def _assertion_mcps(
    assertion_id: str,
    dataset_urn: str,
    custom_type: str,
    description: str,
    logic: str,
    passed: bool | None,
    now_ms: int,
) -> list[MetadataChangeProposalWrapper]:
    aurn = make_assertion_urn(assertion_id)
    info = AssertionInfoClass(
        type=AssertionTypeClass.CUSTOM,
        description=description,
        customAssertion=CustomAssertionInfoClass(type=custom_type, entity=dataset_urn, logic=logic),
        source=make_assertion_source(),
    )
    run = AssertionRunEventClass(
        timestampMillis=now_ms,
        runId=f"m2-{assertion_id}-{now_ms}",
        asserteeUrn=dataset_urn,
        status=AssertionRunStatusClass.COMPLETE,
        assertionUrn=aurn,
        result=AssertionResultClass(type=_result_type(passed)),
    )
    return [
        MetadataChangeProposalWrapper(entityUrn=aurn, aspect=info),
        MetadataChangeProposalWrapper(entityUrn=aurn, aspect=run),
    ]


def build_compliance_mcps(
    feed_id: str, table: str, compliance: Compliance, now_ms: int
) -> list[MetadataChangeProposalWrapper]:
    """Assertions + run events + a merge-patch of tags/properties for one feed
    table dataset. Assertion ids include feed_id + table so they are globally
    unique and re-runnable (a fresh run event drives the badge)."""
    dataset_urn = gtfs_dataset_urn(feed_id, table)
    # feed_id (slug) and table (GTFS name) never contain '.', so the dotted
    # suffix is an unambiguous, collision-safe key for the assertion urn.
    key = f"{feed_id}.{table}"
    mcps: list[MetadataChangeProposalWrapper] = []
    mcps += _assertion_mcps(
        f"gtfs-validation-{key}",
        dataset_urn,
        "GTFS_VALIDATION",
        "GTFS feed validation passes (MobilityData gtfs-validator, 0 errors)",
        "gtfs-validator error count == 0",
        compliance.validation_pass,
        now_ms,
    )
    mcps += _assertion_mcps(
        f"gtfs-freshness-{key}",
        dataset_urn,
        "GTFS_FRESHNESS",
        "Latest service date is current (feed not stale)",
        "max(service end date) >= today",
        compliance.freshness_pass,
        now_ms,
    )
    patch = DatasetPatchBuilder(dataset_urn)
    for prop_key, value in compliance.as_properties().items():
        patch.add_custom_property(prop_key, value)
    # Remove any managed compliance tag that no longer applies (so an at-risk
    # feed that becomes clean sheds its old tags), then add the current set.
    current = set(compliance.tags())
    for tag in MANAGED_TAGS - current:
        patch.remove_tag(make_tag_urn(tag))
    for tag in current:
        patch.add_tag(TagAssociationClass(tag=make_tag_urn(tag)))
    mcps.extend(patch.build())
    return mcps
