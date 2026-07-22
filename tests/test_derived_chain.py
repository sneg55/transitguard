"""Derived-chain emitter: verify the self-authored cross-platform lineage wires
gtfs -> staging -> mart -> export (the rename-propagation path) and that the
models.py spec stays in sync with the dbt SQL files. No dbt/DuckDB/GMS needed."""

from pathlib import Path

from datahub.emitter.mce_builder import make_dataset_urn, make_schema_field_urn
from datahub.metadata.schema_classes import (
    DashboardInfoClass,
    DataPlatformInfoClass,
    SchemaMetadataClass,
    UpstreamLineageClass,
)
from src.features.derived_chain.emitter import build_derived_mcps
from src.features.derived_chain.models import MODELS

WAREHOUSE = Path(__file__).resolve().parent.parent / "warehouse" / "models"


def _fake_schemas() -> dict[str, list[tuple[str, str]]]:
    # Columns derived from each model's declared edges, typed as VARCHAR.
    return {
        m.name: [(c, "VARCHAR") for c in dict.fromkeys(e.out_col for e in m.edges)] for m in MODELS
    }


def _lineage_by_urn(mcps):
    return {m.entityUrn: m.aspect for m in mcps if isinstance(m.aspect, UpstreamLineageClass)}


def _gtfs(name: str) -> str:
    return make_dataset_urn("gtfs", f"arvin.{name}")


def _derived(name: str) -> str:
    return make_dataset_urn("transitguard", f"arvin.{name}")


def test_platform_schema_and_dashboard_present():
    mcps = build_derived_mcps("arvin", _fake_schemas())
    assert any(isinstance(m.aspect, DataPlatformInfoClass) for m in mcps)
    schemas = [m for m in mcps if isinstance(m.aspect, SchemaMetadataClass)]
    assert len(schemas) == len(MODELS)
    dash = [m for m in mcps if isinstance(m.aspect, DashboardInfoClass)]
    assert len(dash) == 1
    assert dash[0].aspect.datasets == [_derived("mart_departures")]


def test_staging_connects_to_gtfs_platform():
    lineage = _lineage_by_urn(build_derived_mcps("arvin", _fake_schemas()))
    stg = lineage[_derived("stg_stops")]
    assert {u.dataset for u in stg.upstreams} == {_gtfs("stops")}
    pairs = {(fg.upstreams[0], fg.downstreams[0]) for fg in stg.fineGrainedLineages}
    assert (
        make_schema_field_urn(_gtfs("stops"), "stop_id"),
        make_schema_field_urn(_derived("stg_stops"), "stop_id"),
    ) in pairs


def test_stop_id_threads_end_to_end():
    lineage = _lineage_by_urn(build_derived_mcps("arvin", _fake_schemas()))
    # mart.stop_id has both staging join legs as upstreams
    mart = lineage[_derived("mart_departures")]
    mart_stop_id = make_schema_field_urn(_derived("mart_departures"), "stop_id")
    mart_sources = {
        fg.upstreams[0] for fg in mart.fineGrainedLineages if fg.downstreams[0] == mart_stop_id
    }
    assert make_schema_field_urn(_derived("stg_stops"), "stop_id") in mart_sources
    assert make_schema_field_urn(_derived("stg_stop_times"), "stop_id") in mart_sources
    # ntd export stop_id comes from the mart
    ntd = lineage[_derived("ntd_stop_export")]
    ntd_pairs = {(fg.upstreams[0], fg.downstreams[0]) for fg in ntd.fineGrainedLineages}
    assert (
        mart_stop_id,
        make_schema_field_urn(_derived("ntd_stop_export"), "stop_id"),
    ) in ntd_pairs


def test_models_spec_matches_sql_files():
    # Every declared model must have a matching dbt .sql file, so the lineage
    # spec cannot silently drift from the transforms that actually run.
    sql_names = {p.stem for p in WAREHOUSE.rglob("*.sql")}
    for model in MODELS:
        assert model.name in sql_names, f"missing warehouse SQL for {model.name}"
