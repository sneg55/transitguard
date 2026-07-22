"""Compliance mapping from validator posture. Pure logic, no jar/network."""

from src.features.validation.compliance import compliance_from_posture


def _posture(**kw) -> dict[str, object]:
    base = {"validated": True, "fails_validation": False, "is_stale": False, "total_error": 0}
    base.update(kw)
    return base


def test_clean_feed_is_ok():
    c = compliance_from_posture(_posture())
    assert c.ntd_certification == "OK"
    assert c.feed_status == "clean"
    assert c.validation_pass is True
    assert c.freshness_pass is True


def test_failing_validation_is_at_risk():
    c = compliance_from_posture(_posture(fails_validation=True, total_error=24))
    assert c.ntd_certification == "AT RISK"
    assert c.feed_status == "fails-validation"
    assert c.validation_pass is False
    assert c.freshness_pass is True
    assert c.validator_errors == "24"


def test_stale_feed_is_at_risk():
    c = compliance_from_posture(_posture(is_stale=True))
    assert c.ntd_certification == "AT RISK"
    assert c.feed_status == "stale"
    assert c.validation_pass is True
    assert c.freshness_pass is False


def test_failing_and_stale():
    c = compliance_from_posture(_posture(fails_validation=True, is_stale=True, total_error=5))
    assert c.feed_status == "fails-validation; stale"
    assert c.ntd_certification == "AT RISK"


def test_unvalidated_feed():
    c = compliance_from_posture(
        {"validated": False, "fails_validation": None, "is_stale": None, "total_error": None}
    )
    assert c.ntd_certification == "AT RISK"
    assert "unvalidated" in c.feed_status
    assert c.validation_pass is None
    assert c.freshness_pass is None
    assert c.validator_errors == "unknown"


def test_unknown_freshness_is_not_certified():
    # Validation passes but the feed has no readable service date: unknown
    # freshness must NOT be treated as a pass.
    c = compliance_from_posture(_posture(is_stale=None))
    assert c.ntd_certification == "AT RISK"
    assert c.feed_status == "freshness-unknown"
    assert c.freshness_pass is None


def test_tags_clean_vs_at_risk():
    assert compliance_from_posture(_posture()).tags() == ["ntd-certified"]
    at_risk = compliance_from_posture(_posture(fails_validation=True, total_error=3))
    assert "ntd-at-risk" in at_risk.tags()
    assert "fails-validation" in at_risk.tags()
    assert "ntd-certified" not in at_risk.tags()
