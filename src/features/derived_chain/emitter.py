"""Emit the derived warehouse chain into DataHub: one dataset per dbt model on
the `transitguard` platform, with column-level lineage pointing back at the raw
`gtfs` datasets, plus a departures Dashboard entity. Lineage is authored here
(from models.MODELS) rather than by DataHub's dbt source, so it connects
directly to the custom gtfs platform and a stops.stop_id rename propagates
through the whole chain."""

from datahub.emitter.mce_builder import (
    make_dashboard_urn,
    make_data_platform_urn,
    make_dataset_urn,
    make_schema_field_urn,
)
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
    AuditStampClass,
    ChangeAuditStampsClass,
    DashboardInfoClass,
    DashboardKeyClass,
    DataPlatformInfoClass,
    DatasetLineageTypeClass,
    DatasetPropertiesClass,
    FineGrainedLineageClass,
    FineGrainedLineageDownstreamTypeClass,
    FineGrainedLineageUpstreamTypeClass,
    NumberTypeClass,
    OtherSchemaClass,
    PlatformTypeClass,
    SchemaFieldClass,
    SchemaFieldDataTypeClass,
    SchemaMetadataClass,
    StringTypeClass,
    UpstreamClass,
    UpstreamLineageClass,
)
from src.features.derived_chain.models import (
    DERIVED_PLATFORM,
    GTFS_PLATFORM,
    MODELS,
    DerivedModel,
)

DASHBOARD_TOOL = "transitguard"
# Fixed audit time so emitted metadata is deterministic (2024-01-01 UTC, ms).
AUDIT_TIME_MS = 1704067200000
ACTOR = "urn:li:corpuser:transitguard"

_NUMERIC_DUCKDB = {
    "DOUBLE",
    "FLOAT",
    "REAL",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "SMALLINT",
    "TINYINT",
    "UINTEGER",
    "UBIGINT",
    "USMALLINT",
    "UTINYINT",
}


def _is_numeric(dtype: str) -> bool:
    d = dtype.upper()
    return d in _NUMERIC_DUCKDB or d.startswith(("DECIMAL", "NUMERIC"))


def _derived_urn(feed_id: str, model: str) -> str:
    return make_dataset_urn(DERIVED_PLATFORM, f"{feed_id}.{model}")


def _upstream_urn(feed_id: str, kind: str, ref: str) -> str:
    if kind == "gtfs":
        return make_dataset_urn(GTFS_PLATFORM, f"{feed_id}.{ref}")
    return _derived_urn(feed_id, ref)


def _layer(model: str) -> str:
    if model.startswith("stg_"):
        return "staging"
    if model.startswith("mart_"):
        return "mart"
    return "export"


def _schema_mcp(
    feed_id: str, model: str, columns: list[tuple[str, str]]
) -> MetadataChangeProposalWrapper:
    fields = [
        SchemaFieldClass(
            fieldPath=name,
            type=SchemaFieldDataTypeClass(
                type=NumberTypeClass() if _is_numeric(dtype) else StringTypeClass()
            ),
            nativeDataType=dtype,
            nullable=True,
        )
        for name, dtype in columns
    ]
    schema = SchemaMetadataClass(
        schemaName=f"{feed_id}.{model}",
        platform=make_data_platform_urn(DERIVED_PLATFORM),
        version=0,
        hash="",
        platformSchema=OtherSchemaClass(rawSchema=",".join(n for n, _ in columns)),
        fields=fields,
    )
    return MetadataChangeProposalWrapper(entityUrn=_derived_urn(feed_id, model), aspect=schema)


def _props_mcp(feed_id: str, model: str) -> MetadataChangeProposalWrapper:
    aspect = DatasetPropertiesClass(
        name=f"{feed_id}.{model}",
        description=f"dbt-duckdb {_layer(model)} model {model} for feed {feed_id}",
        customProperties={"feed_id": feed_id, "layer": _layer(model), "dbt_model": model},
    )
    return MetadataChangeProposalWrapper(entityUrn=_derived_urn(feed_id, model), aspect=aspect)


def _lineage_mcp(feed_id: str, model: DerivedModel) -> MetadataChangeProposalWrapper:
    down_urn = _derived_urn(feed_id, model.name)
    upstreams = [
        UpstreamClass(
            dataset=_upstream_urn(feed_id, kind, ref),
            type=DatasetLineageTypeClass.TRANSFORMED,
        )
        for kind, ref in model.upstreams
    ]
    fine = [
        FineGrainedLineageClass(
            upstreamType=FineGrainedLineageUpstreamTypeClass.FIELD_SET,
            upstreams=[
                make_schema_field_urn(_upstream_urn(feed_id, e.up_kind, e.up_ref), e.up_col)
            ],
            downstreamType=FineGrainedLineageDownstreamTypeClass.FIELD_SET,
            downstreams=[make_schema_field_urn(down_urn, e.out_col)],
            transformOperation=f"dbt::{model.name}",
            confidenceScore=1.0,
        )
        for e in model.edges
    ]
    aspect = UpstreamLineageClass(upstreams=upstreams, fineGrainedLineages=fine)
    return MetadataChangeProposalWrapper(entityUrn=down_urn, aspect=aspect)


def _platform_info_mcp() -> MetadataChangeProposalWrapper:
    return MetadataChangeProposalWrapper(
        entityUrn=make_data_platform_urn(DERIVED_PLATFORM),
        aspect=DataPlatformInfoClass(
            name=DERIVED_PLATFORM,
            type=PlatformTypeClass.OTHERS,
            datasetNameDelimiter=".",
            displayName="TransitGuard Warehouse",
        ),
    )


def _dashboard_mcps(feed_id: str, source_models: list[str]) -> list[MetadataChangeProposalWrapper]:
    dash_id = f"{feed_id}_departures"
    dash_urn = make_dashboard_urn(DASHBOARD_TOOL, dash_id)
    stamps = ChangeAuditStampsClass(
        created=AuditStampClass(time=AUDIT_TIME_MS, actor=ACTOR),
        lastModified=AuditStampClass(time=AUDIT_TIME_MS, actor=ACTOR),
    )
    return [
        MetadataChangeProposalWrapper(
            entityUrn=dash_urn,
            aspect=DashboardKeyClass(dashboardTool=DASHBOARD_TOOL, dashboardId=dash_id),
        ),
        MetadataChangeProposalWrapper(
            entityUrn=dash_urn,
            aspect=DashboardInfoClass(
                title=f"{feed_id} Departures Board",
                description=f"Rider-facing departures board for feed {feed_id}",
                lastModified=stamps,
                datasets=[_derived_urn(feed_id, m) for m in source_models],
            ),
        ),
    ]


def build_derived_mcps(
    feed_id: str, model_schemas: dict[str, list[tuple[str, str]]]
) -> list[MetadataChangeProposalWrapper]:
    """Build all derived-chain metadata: platform info, per-model schema /
    properties / column-level lineage, and the departures dashboard.
    model_schemas maps model name -> [(column, duckdb_type), ...]."""
    mcps: list[MetadataChangeProposalWrapper] = [_platform_info_mcp()]
    for model in MODELS:
        columns = model_schemas.get(model.name, [])
        mcps.append(_schema_mcp(feed_id, model.name, columns))
        mcps.append(_props_mcp(feed_id, model.name))
        mcps.append(_lineage_mcp(feed_id, model))
    dashboard_sources = [m.name for m in MODELS if m.is_dashboard_source]
    mcps.extend(_dashboard_mcps(feed_id, dashboard_sources))
    return mcps
