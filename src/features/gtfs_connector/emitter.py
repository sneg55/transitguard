"""Turn a GTFS feed zip into DataHub metadata: one dataset per GTFS table with a
real schema, plus column-level foreign-key lineage. This is the M0/M1 connector
core (docs/transitguard-spec.md section 5.1). It only emits lineage that GTFS
foreign keys actually define, so nothing here is manufactured."""

import csv
import io
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from datahub.emitter.mce_builder import (
    make_data_platform_urn,
    make_dataset_urn,
    make_schema_field_urn,
)
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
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
from src.features.gtfs_connector.gtfs_spec import is_numeric_field, resolve_foreign_keys

PLATFORM = "gtfs"


@dataclass
class FeedTable:
    fields: list[str]
    rows: int


def parse_feed(zip_path: Path) -> dict[str, FeedTable]:
    """Read a GTFS zip into {table_name: FeedTable(fields, rows)}."""
    tables: dict[str, FeedTable] = {}
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(z.namelist()):
            if not name.lower().endswith(".txt"):
                continue
            table = Path(name).stem
            with z.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8-sig"))
                header = next(reader, [])
                rows = sum(1 for _ in reader)
            tables[table] = FeedTable(fields=[h.strip() for h in header], rows=rows)
    return tables


def _dataset_urn(feed_id: str, table: str, env: str) -> str:
    return make_dataset_urn(PLATFORM, f"{feed_id}.{table}", env)


def _schema_field(name: str) -> SchemaFieldClass:
    numeric = is_numeric_field(name)
    return SchemaFieldClass(
        fieldPath=name,
        type=SchemaFieldDataTypeClass(type=NumberTypeClass() if numeric else StringTypeClass()),
        nativeDataType="number" if numeric else "string",
        nullable=True,
    )


def _schema_mcp(
    feed_id: str, table: str, ftable: FeedTable, env: str
) -> MetadataChangeProposalWrapper:
    schema = SchemaMetadataClass(
        schemaName=f"{feed_id}.{table}",
        platform=make_data_platform_urn(PLATFORM),
        version=0,
        hash="",
        platformSchema=OtherSchemaClass(rawSchema=",".join(ftable.fields)),
        fields=[_schema_field(name) for name in ftable.fields],
    )
    return MetadataChangeProposalWrapper(entityUrn=_dataset_urn(feed_id, table, env), aspect=schema)


def _props_mcp(
    feed_id: str,
    table: str,
    ftable: FeedTable,
    feed_props: dict[str, str],
    env: str,
) -> MetadataChangeProposalWrapper:
    custom = {"gtfs_table": table, "row_count": str(ftable.rows), "feed_id": feed_id}
    custom.update({k: str(v) for k, v in feed_props.items() if v is not None})
    aspect = DatasetPropertiesClass(
        name=f"{feed_id}.{table}",
        description=f"GTFS {table}.txt for feed {feed_id}",
        customProperties=custom,
    )
    return MetadataChangeProposalWrapper(entityUrn=_dataset_urn(feed_id, table, env), aspect=aspect)


def _lineage_mcp(
    feed_id: str,
    child: str,
    edges: list[tuple[str, str, str, str]],
    env: str,
) -> MetadataChangeProposalWrapper:
    child_urn = _dataset_urn(feed_id, child, env)
    parents: dict[str, str] = {}
    fine: list[FineGrainedLineageClass] = []
    for _, child_field, parent, parent_field in edges:
        parent_urn = _dataset_urn(feed_id, parent, env)
        parents[parent] = parent_urn
        fine.append(
            FineGrainedLineageClass(
                upstreamType=FineGrainedLineageUpstreamTypeClass.FIELD_SET,
                upstreams=[make_schema_field_urn(parent_urn, parent_field)],
                downstreamType=FineGrainedLineageDownstreamTypeClass.FIELD_SET,
                downstreams=[make_schema_field_urn(child_urn, child_field)],
                transformOperation="gtfs_foreign_key",
                confidenceScore=1.0,
            )
        )
    aspect = UpstreamLineageClass(
        upstreams=[
            UpstreamClass(dataset=urn, type=DatasetLineageTypeClass.TRANSFORMED)
            for urn in parents.values()
        ],
        fineGrainedLineages=fine,
    )
    return MetadataChangeProposalWrapper(entityUrn=child_urn, aspect=aspect)


def _platform_info_mcp() -> MetadataChangeProposalWrapper:
    return MetadataChangeProposalWrapper(
        entityUrn=make_data_platform_urn(PLATFORM),
        aspect=DataPlatformInfoClass(
            name=PLATFORM,
            type=PlatformTypeClass.OTHERS,
            datasetNameDelimiter=".",
            displayName="GTFS",
        ),
    )


def build_mcps(
    feed_id: str,
    tables: dict[str, FeedTable],
    feed_props: dict[str, str] | None = None,
    env: str = "PROD",
) -> list[MetadataChangeProposalWrapper]:
    """Build all metadata for one feed: platform info, per-table schema and
    properties, and column-level FK lineage grouped by child table."""
    props = feed_props or {}
    mcps: list[MetadataChangeProposalWrapper] = [_platform_info_mcp()]
    for table, ftable in tables.items():
        mcps.append(_schema_mcp(feed_id, table, ftable, env))
        mcps.append(_props_mcp(feed_id, table, ftable, props, env))
    by_child: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
    for edge in resolve_foreign_keys(frozenset(tables)):
        by_child[edge[0]].append(edge)
    for child, edges in by_child.items():
        mcps.append(_lineage_mcp(feed_id, child, edges, env))
    return mcps
