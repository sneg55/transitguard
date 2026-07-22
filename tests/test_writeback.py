"""Governed write-back tests (pure: no GMS, no agent invocation)."""

import json

import pytest
from datahub.metadata.schema_classes import (
    AssertionResultTypeClass,
    AssertionRunEventClass,
)
from src.entrypoints.govern import confirmed, load_verdict, validate_table
from src.features.writeback.governance import (
    PENDING_TAG,
    build_resolution_mcps,
    build_writeback_mcps,
    governable,
    source_urn,
)

SOURCE = "urn:li:dataset:(urn:li:dataPlatform:gtfs,clallam.stop_times,PROD)"
MART = "urn:li:dataset:(urn:li:dataPlatform:transitguard,clallam.mart_departures,PROD)"
DASH = "urn:li:dashboard:(transitguard,clallam_departures)"

VERDICT = {
    "safe_to_ship": False,
    "affected_datasets": [MART, DASH],
    "summary": "renaming stop_id breaks the ntd export",
    "ntd_certification": "AT RISK",
    "breaks_ntd_export": True,
}


def _tag_targets(mcps) -> set[str]:
    return {m.entityUrn for m in mcps if getattr(m, "aspectName", None) == "globalTags"}


def _props(mcps, urn: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in mcps:
        if m.entityUrn == urn and getattr(m, "aspectName", None) == "datasetProperties":
            for op in json.loads(m.aspect.value):
                if op["path"].startswith("/customProperties/"):
                    out[op["path"].rsplit("/", 1)[-1]] = op["value"]
    return out


def _run_results(mcps) -> list[str]:
    return [m.aspect.result.type for m in mcps if isinstance(m.aspect, AssertionRunEventClass)]


# ---- governable ----


def test_governable_only_on_definite_not_safe():
    assert governable({"safe_to_ship": False}) is True
    assert governable({"safe_to_ship": True}) is False
    assert governable({"safe_to_ship": "unknown"}) is False
    assert governable({}) is False
    assert governable(None) is False


# ---- write-back ----


def test_writeback_tags_source_and_affected_datasets_only():
    mcps = build_writeback_mcps("clallam", "stop_times", "rename stop_id", VERDICT, 111)
    targets = _tag_targets(mcps)
    assert SOURCE in targets  # the changed source table
    assert MART in targets  # the affected downstream dataset
    assert DASH not in targets  # a dashboard is not a dataset -> not patchable, skipped


def test_writeback_tag_is_pending_breaking_change():
    mcps = build_writeback_mcps("clallam", "stop_times", "rename stop_id", VERDICT, 111)
    tag_ops = [
        op
        for m in mcps
        if getattr(m, "aspectName", None) == "globalTags"
        for op in json.loads(m.aspect.value)["patch"]
    ]
    assert tag_ops  # at least one tag op
    assert all(PENDING_TAG in op["path"] for op in tag_ops)


def test_writeback_records_finding_as_properties_on_source_only():
    mcps = build_writeback_mcps("clallam", "stop_times", "rename stop_id", VERDICT, 111)
    src_props = _props(mcps, SOURCE)
    assert src_props["pending_change"] == "rename stop_id"
    assert src_props["pending_change_safe_to_ship"] == "false"
    assert src_props["pending_change_ntd_certification"] == "AT RISK"
    assert "mart_departures" in src_props["pending_change_affected"]
    assert _props(mcps, MART) == {}  # downstream datasets get the tag but not the finding props


def test_writeback_fails_the_safe_to_ship_assertion():
    mcps = build_writeback_mcps("clallam", "stop_times", "rename stop_id", VERDICT, 111)
    assert _run_results(mcps) == [AssertionResultTypeClass.FAILURE]


def test_writeback_refuses_non_governable_verdict():
    with pytest.raises(ValueError, match="not governable"):
        build_writeback_mcps("clallam", "stop_times", "x", {"safe_to_ship": "unknown"}, 111)


def test_writeback_skips_malformed_affected_urns():
    # affected_datasets comes from agent output; a malformed string must not become
    # a patch target (it would fail mid-emit after earlier records already landed).
    verdict = {**VERDICT, "affected_datasets": [MART, "urn:li:dataset:garbage", "not-a-urn"]}
    targets = _tag_targets(build_writeback_mcps("clallam", "stop_times", "x", verdict, 111))
    assert targets == {SOURCE, MART}  # only the source + the one well-formed dataset URN


# ---- resolution ----


def test_resolution_removes_tag_and_passes_assertion():
    mcps = build_resolution_mcps("clallam", "stop_times", [MART], "rename stop_id", 222)
    assert _run_results(mcps) == [AssertionResultTypeClass.SUCCESS]
    remove_ops = [
        op
        for m in mcps
        if getattr(m, "aspectName", None) == "globalTags"
        for op in json.loads(m.aspect.value)["patch"]
    ]
    assert remove_ops and all(op["op"] == "remove" for op in remove_ops)
    assert source_urn("clallam", "stop_times") == SOURCE


# ---- confirm gate + loaders ----


def test_confirm_gate():
    assert confirmed(True) is True  # --yes bypasses
    assert confirmed(False, reader=lambda _: "y") is True
    assert confirmed(False, reader=lambda _: "yes") is True
    assert confirmed(False, reader=lambda _: "") is False  # empty = abort
    assert confirmed(False, reader=lambda _: "n") is False

    def _eof(_):
        raise EOFError

    assert confirmed(False, reader=_eof) is False  # non-interactive stdin = abort


def test_load_verdict_roundtrip_and_rejects_incomplete(tmp_path):
    good = tmp_path / "v.json"
    good.write_text(json.dumps(VERDICT))
    assert load_verdict(good)["safe_to_ship"] is False

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"safe_to_ship": False}))  # missing the other required keys
    with pytest.raises(ValueError, match="not a verdict"):
        load_verdict(bad)


def test_validate_table_rejects_bad_names():
    validate_table("stop_times")  # ok
    for bad in ("../etc", "stop times", "Stop", ""):
        with pytest.raises(ValueError, match="invalid table"):
            validate_table(bad)
