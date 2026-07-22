"""Prompt construction for the change-impact agent. The agent is Claude Code run
headlessly (`claude -p`) and grounded by the DataHub MCP server (.mcp.json); this
module builds the instruction that tells it how to reason over the lineage and
compliance metadata. Kept pure so it is unit-testable without invoking Claude."""

# The read-only DataHub MCP tools the agent is allowed to call.
DATAHUB_TOOLS: tuple[str, ...] = (
    "mcp__datahub__get_lineage",
    "mcp__datahub__get_lineage_paths_between",
    "mcp__datahub__list_schema_fields",
    "mcp__datahub__get_entities",
    "mcp__datahub__search",
    "mcp__datahub__get_dataset_queries",
)

GTFS_PLATFORM = "gtfs"
DERIVED_PLATFORM = "transitguard"

_GROUNDED_INSTRUCTIONS = """\
Use the DataHub MCP tools to answer, grounded in the real lineage and compliance \
metadata. Do NOT guess or rely on general GTFS knowledge for what is downstream or \
whether the feed is compliant — every such claim must come from a tool result.

The feed's GTFS tables are DataHub datasets on platform `urn:li:dataPlatform:gtfs`, \
named `{feed_id}.<table>`, e.g. `urn:li:dataset:(urn:li:dataPlatform:gtfs,{feed_id}.stop_times,PROD)`. \
Derived warehouse models are on platform `transitguard` (`{feed_id}.stg_*`, \
`{feed_id}.mart_departures`, `{feed_id}.ntd_stop_export`), plus a departures Dashboard.

Steps:
1. If the change targets a column, call `list_schema_fields` on the table to confirm \
the column, then `get_lineage(urn=<table urn>, upstream=false, column="<col>")` to get \
the exact column-level downstream set. Use `get_lineage_paths_between` to confirm the \
path to `{feed_id}.ntd_stop_export` (the federal NTD report export) if relevant.
2. Read compliance from `get_entities([<urns>])`: use the inline `health` array \
(entries with `type=="ASSERTIONS"` give PASS/FAIL and the failing assertion in `causes`) \
and `customProperties` (`ntd_certification`, `feed_status`, `validator_errors`). Do NOT \
call `get_dataset_assertions` — it is unavailable on this deployment.
3. Decide the NTD compliance consequence: is the feed compliant now, and does the change \
reach `ntd_stop_export` (the NTD report)?

Compliance phrasing guardrail: frame findings as "at risk of NTD non-compliance / funding \
eligibility", never a dollar penalty."""

_BLIND_INSTRUCTIONS = """\
You do NOT have a data catalog, lineage graph, or any compliance metadata for this feed. \
You have ONLY the raw GTFS feed's schema, shown below. Answer from that schema alone. For \
anything about downstream systems, dashboards, the NTD export, or the feed's current \
compliance / validation status that the raw schema cannot tell you, answer "unknown" — do \
not guess, infer, or invent it.

RAW FEED SUMMARY (the raw feed only — files, service dates, tables/columns/rows):
{feed_schema}"""

_OUTPUT_CONTRACT = """\
Then produce:
- A short plain-language impact statement (2-4 sentences): what breaks downstream and the \
NTD compliance consequence.
- End your reply with a fenced ```json block, and NOTHING after it, containing exactly \
these keys:
{{"feed_is_valid": true|false|"unknown", "feed_is_current": true|false|"unknown", \
"affected_datasets": ["<dataset urn>", ...], "breaks_ntd_export": true|false|"unknown", \
"ntd_certification": "OK"|"AT RISK"|"unknown", "safe_to_ship": true|false|"unknown", \
"summary": "<one sentence>"}}
- `feed_is_valid`: does the feed pass GTFS validation (0 errors)? `feed_is_current`: is the \
latest service date not in the past? `affected_datasets`: downstream datasets/dashboards a \
column change breaks. `breaks_ntd_export`: does it reach the NTD stop export?
Use "unknown" (and an empty affected_datasets list) for anything you cannot determine from \
what you were actually given — never guess."""


def build_prompt(feed_id: str, change: str, *, grounded: bool = True, feed_schema: str = "") -> str:
    """Build the impact-analysis prompt. grounded=True gives the DataHub-grounded
    instructions (with-context). grounded=False is the isolated blind baseline used
    by the benchmark: it gets only feed_schema (raw tables/columns), no lineage or
    compliance graph."""
    header = (
        "You are TransitGuard's change-impact analyst for GTFS transit feeds that a "
        "transit agency catalogs in DataHub, tied to its federal NTD reporting.\n\n"
        f"FEED: {feed_id}\n"
        f"PROPOSED CHANGE OR EVENT: {change}\n\n"
    )
    body = (
        _GROUNDED_INSTRUCTIONS.format(feed_id=feed_id)
        if grounded
        else _BLIND_INSTRUCTIONS.format(feed_schema=feed_schema or "(none provided)")
    )
    return f"{header}{body}\n\n{_OUTPUT_CONTRACT}"
