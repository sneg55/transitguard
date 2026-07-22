"""Impact-agent tests: prompt construction, verdict extraction, and the runner's
command assembly / envelope validation (claude is mocked -- no real invocation)."""

import json
import zipfile
from pathlib import Path

import pytest
import src.entrypoints.impact_agent as ia
from src.entrypoints.impact_agent import extract_structured, feed_summary
from src.features.impact_agent.prompt import build_prompt

VERDICT = (
    '{"feed_is_valid": false, "feed_is_current": true, '
    '"affected_datasets": ["urn:x"], "breaks_ntd_export": true, '
    '"ntd_certification": "AT RISK", "safe_to_ship": false, '
    '"summary": "breaks downstream"}'
)


class _FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _envelope(result: str, *, is_error=False) -> str:
    return json.dumps({"is_error": is_error, "result": result, "num_turns": 3})


def _mock_claude(monkeypatch, proc: _FakeProc) -> dict:
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["cwd"] = kwargs.get("cwd")
        return proc

    monkeypatch.setattr(ia, "_claude_bin", lambda: "claude")
    monkeypatch.setattr(ia.subprocess, "run", fake_run)
    return captured


def _make_feed(tmp_path: Path) -> Path:
    path = tmp_path / "feed.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("stops.txt", "stop_id,stop_name\nS1,One\n")
        z.writestr("stop_times.txt", "trip_id,stop_id,stop_sequence\nT1,S1,1\n")
    return path


# ---- prompt construction ----


def test_grounded_prompt_has_feed_and_tool_guidance():
    p = build_prompt("clallam", "rename column stop_id in stop_times", grounded=True)
    assert "clallam" in p
    assert "get_lineage" in p
    assert "urn:li:dataPlatform:gtfs,clallam.stop_times" in p
    assert "never a dollar penalty" in p


def test_blind_prompt_embeds_schema_and_omits_lineage():
    p = build_prompt(
        "clallam",
        "the feed failed validation",
        grounded=False,
        feed_schema="- stops: stop_id, stop_name",
    )
    assert "do NOT have a data catalog" in p
    assert "- stops: stop_id, stop_name" in p  # raw schema embedded
    assert "get_lineage" not in p  # no lineage tooling
    assert '"unknown"' in p  # contract allows unknown


# ---- verdict extraction ----


def test_extract_structured_takes_last_valid_block():
    text = f'```json\n{{"stale": 1}}\n```\nprose\n```json\n{VERDICT}\n```'
    out = extract_structured(text)
    assert out is not None
    assert out["safe_to_ship"] is False
    assert out["breaks_ntd_export"] is True


def test_extract_structured_rejects_missing_keys():
    assert extract_structured('```json\n{"safe_to_ship": false}\n```') is None


def test_extract_structured_handles_missing_or_bad():
    assert extract_structured("no json here") is None
    assert extract_structured("```json\n{not valid}\n```") is None
    assert extract_structured("") is None


# ---- schema rendering ----


def test_feed_summary_has_tables_dates_and_files(tmp_path: Path):
    text = feed_summary(_make_feed(tmp_path))
    assert "- stops: 1 rows | stop_id, stop_name" in text
    assert "- stop_times: 1 rows | trip_id, stop_id, stop_sequence" in text
    assert "Latest service date" in text
    assert "Base GTFS files present" in text


def test_feed_summary_flags_missing_required_files(tmp_path: Path):
    # The synthetic feed has only stops + stop_times, so agency/routes/trips/calendar
    # are missing and the summary must say so (a blind analyst can see completeness).
    text = feed_summary(_make_feed(tmp_path))
    assert "MISSING required:" in text
    assert "calendar" in text


# ---- runner command assembly / envelope validation ----


def test_grounded_run_wires_mcp_and_tools(monkeypatch):
    cap = _mock_claude(monkeypatch, _FakeProc(0, _envelope(f"ok\n```json\n{VERDICT}\n```")))
    ia.run_agent("clallam", "rename stop_id", grounded=True)
    cmd = cap["cmd"]
    assert "--mcp-config" in cmd and "--strict-mcp-config" in cmd
    assert "--allowed-tools" in cmd and "mcp__datahub__get_lineage" in cmd
    assert cap["cwd"] is not None  # isolated temp dir


def test_blind_run_isolates_and_withholds_datahub(monkeypatch, tmp_path: Path):
    cap = _mock_claude(monkeypatch, _FakeProc(0, _envelope(f"ok\n```json\n{VERDICT}\n```")))
    ia.run_agent("clallam", "rename stop_id", grounded=False, feed_zip=_make_feed(tmp_path))
    cmd = cap["cmd"]
    assert "--mcp-config" not in cmd  # no DataHub graph
    assert "--disallowed-tools" in cmd and "Bash" in cmd  # can't reach GMS/repo
    assert "- stops: 1 rows | stop_id, stop_name" in cmd[2]  # raw feed summary in the prompt


def test_run_agent_rejects_invalid_feed_id(monkeypatch):
    _mock_claude(monkeypatch, _FakeProc(0, _envelope("x")))
    with pytest.raises(ValueError, match="invalid feed_id"):
        ia.run_agent("../etc", "x", grounded=True)


def test_run_agent_raises_on_error_envelope(monkeypatch):
    _mock_claude(monkeypatch, _FakeProc(0, _envelope("refused", is_error=True)))
    with pytest.raises(RuntimeError, match="error envelope"):
        ia.run_agent("clallam", "x", grounded=True)


def test_run_agent_raises_on_nonzero_exit(monkeypatch):
    _mock_claude(monkeypatch, _FakeProc(1, "", "boom"))
    with pytest.raises(RuntimeError, match="claude -p failed"):
        ia.run_agent("clallam", "x", grounded=True)
