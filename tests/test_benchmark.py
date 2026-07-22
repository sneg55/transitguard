"""Benchmark scoring + cache tests (pure / no agent invocation)."""

import src.entrypoints.run_benchmark as rb
from src.features.benchmark.scoring import score_verdict

MART = "urn:li:dataset:(urn:li:dataPlatform:transitguard,clallam.mart_departures,PROD)"


def test_all_correct_scores_one():
    verdict = {"affected_datasets": [MART], "breaks_ntd_export": True}
    gt = {"affected_contains": ["clallam.mart_departures"], "breaks_ntd_export": True}
    assert score_verdict(verdict, gt) == 1.0


def test_missing_verdict_scores_zero():
    gt = {"ntd_certification": "AT RISK", "safe_to_ship": False}
    assert score_verdict(None, gt) == 0.0


def test_blind_unknown_fails_impact_checks():
    blind = {"affected_datasets": [], "breaks_ntd_export": "unknown"}
    gt = {"affected_contains": ["clallam.ntd_stop_export"], "breaks_ntd_export": True}
    assert score_verdict(blind, gt) == 0.0


def test_no_downstream_scored_on_definite_no_not_empty_list():
    # The verified answer is breaks_ntd_export=false. Grounded gives the definite
    # no (1.0); blind's "unknown" (empty list means it doesn't know) fails (0.0).
    gt = {"breaks_ntd_export": False}
    assert score_verdict({"affected_datasets": [], "breaks_ntd_export": False}, gt) == 1.0
    assert score_verdict({"affected_datasets": [], "breaks_ntd_export": "unknown"}, gt) == 0.0


def test_affected_contains_is_anchored():
    # A fabricated suffixed name must NOT earn credit for the real dataset.
    fake = "urn:li:dataset:(urn:li:dataPlatform:transitguard,clallam.mart_departures-copy,PROD)"
    gt = {"affected_contains": ["clallam.mart_departures"]}
    assert score_verdict({"affected_datasets": [fake]}, gt) == 0.0
    assert score_verdict({"affected_datasets": [MART]}, gt) == 1.0


def test_partial_credit():
    verdict = {"ntd_certification": "AT RISK", "safe_to_ship": True}
    gt = {"ntd_certification": "AT RISK", "safe_to_ship": False}
    assert score_verdict(verdict, gt) == 0.5


def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(rb, "CACHE", tmp_path / "c.json")
    rb._save_cache({"q:grounded": {"verdict": {"safe_to_ship": False}}})
    assert rb._load_cache() == {"q:grounded": {"verdict": {"safe_to_ship": False}}}


def test_cache_corruption_starts_fresh(tmp_path, monkeypatch):
    corrupt = tmp_path / "c.json"
    corrupt.write_text("{not valid json")
    monkeypatch.setattr(rb, "CACHE", corrupt)
    assert rb._load_cache() == {}
