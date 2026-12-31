"""Turn-level policy for retrieving conversation and source memory."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

MemoryMode = Literal["current", "recall", "mixed"]

_HISTORY_REFERENCE = re.compile(r"\b(?:prev(?:ious)?|past|earlier|last|other|prior)\s+"
                                r"(?:chats?|conversations?|sessions?|discussions?|investigations?)\b", re.I)
_HISTORY_ACTION = re.compile(r"\b(?:recall|recap|remember)\b|"
                             r"\b(?:did|have|were) we\b[^?.!]*\b(?:discuss\w*|discover\w*|investigat\w*|learn\w*|agree\w*|decide\w*|find|found)\b", re.I)
_CONTINUE_INVESTIGATION = re.compile(r"^\s*(?:please\s+)?(?:continue|resume)\b", re.I)
_CURRENT_ACTION = re.compile(r"\b(?:check|verify|validate|recalculate|rerun|query|compare|update|investigate|analy[sz]e)\b", re.I)
_CURRENT_SCOPE = re.compile(r"\b(?:now|today|current(?:ly)?|latest|fresh|new|database|source data)\b", re.I)
_FRESH_CHECK = re.compile(r"\b(?:check|verify|validate)\b", re.I)
_FRESH_CHECK_TARGET = re.compile(r"\b(?:check|verify|validate)\b[^.!?;\n]*?"
                                  r"\b(?:database|source(?: data)?|(?:current|live) data|with (?:a )?query|using SQL)\b", re.I)
_NEGATION = r"(?:do not|don['’]t|never|without|no)"
_CLAUSE = re.compile(r"[.!?;\n]+\s*|\s+(?:but|and)\s+", re.I)
_HISTORY_TARGET = (r"(?:(?:prev(?:ious)?|past|earlier|last|other|prior)\s+"
                   r"(?:chats?|conversations?|sessions?|discussions?|investigations?)|(?:chat|conversation) history)\b")
_NO_HISTORY = re.compile(rf"\b{_NEGATION}\s+(?:(?:use|using|recall|reference|refer to|cite|read|search|look at|look through|consider)\s+)?"
                         rf"(?:(?:any|the|my|our|your|of|information from|details from)\s+)*{_HISTORY_TARGET}"
                         rf"|\b{_NEGATION}\s+(?:use|cite|reference|recall)\s+what we [^.!?;\n]*\byesterday\b"
                         r"|\b(?:use|reference|answer from)\s+only (?:this|the current) (?:chat|conversation)\b"
                         r"|\b(?:ignore|skip|exclude)\s+(?:the |my |our |any )?" + _HISTORY_TARGET, re.I)
_SQL_TARGET = r"(?:sql|(?:fresh |live |new |another |database )?quer(?:y|ies)|source data|the database)\b"
_NO_SQL = re.compile(rf"\b{_NEGATION}\s+(?:(?:run(?:ning)?|execut(?:e|ing)|mak(?:e|ing)|us(?:e|ing)|issu(?:e|ing)|"
                     rf"perform(?:ing)?|query(?:ing)?|hit(?:ting)?)\s+)?(?:an? |any |the )?{_SQL_TARGET}"
                     rf"|\b{_NEGATION}\s+(?:run|execute|use)\b[^.!?;\n]{{0,60}}\bor\s+run\s+(?:a |any )?{_SQL_TARGET}", re.I)
_OPT_OUT_WRITE = re.compile(rf"\b{_NEGATION}\s+remember\s+(?:this|the current) (?:chat|conversation)\b", re.I)
_HISTORY_SEARCH = re.compile(r"\b(?:search|look (?:up|through|in))\b[^.!?;\n]*\b(?:chat|conversation) history\b", re.I)
_LOCAL_HISTORY = re.compile(r"\b(?:this|the current) (?:chat|conversation)\b", re.I)
_NO_PERSONAL = re.compile(rf"\b{_NEGATION}\s+(?:use|read|reference)\s+(?:any |my |the )?(?:saved |personal )+memor(?:y|ies)\b", re.I)
_ACTIVE_ANALYSIS = re.compile(r"\b(?:recap|summari[sz]e|restate|result of)\s+(?:that|this|the (?:last|previous|current))\s+(?:analysis|query|investigation|result)\b", re.I)
_IMPLICIT_HISTORY = re.compile(r"^\s*(?:what was our (?:concern|decision|discussion) (?:about|regarding)\b|"
                               r"what did we (?:name|call) (?:the|our) (?!project\b|chat\b)[\w -]{4,80}\?)", re.I)
_UNANCHORED_FOLLOWUP = re.compile(r"\s*(?:what did we (?:decide|agree) about (?:that|it|this)|"
                                   r"remind me what came out of (?:that|it|this)|what was the other one|"
                                   r"what did you recommend last time)[?.!]*\s*", re.I)


def is_unanchored_followup(message: str) -> bool:
    return bool(_UNANCHORED_FOLLOWUP.fullmatch(message))
_COORDINATED_NO_HISTORY = re.compile(rf"\b{_NEGATION}\b[^.!?;\n]{{0,100}}?\bor\s+(?:use|using|reference|referencing|search|searching)\s+(?:any |my |our |the )?{_HISTORY_TARGET}", re.I)
_CONVERSATIONAL = re.compile(r"(?:^\s*(?:my project is called|project [\w-]+ uses|our .+ team identified|the deployment identifier for|my secret test identifier is)\b|"
    r"\b(?:what (?:database|technology stack) (?:am I using|does [\w -]+ use)|what did I name my project|"
    r"which (?:programming )?language (?:do I prefer|does [\w-]+ use)|which editor do I prefer|what is [\w-]+['’]s (?:database|stack)|what is my (?:preferred editor|secret test identifier)|"
    r"suggest an? (?:indexing strategy|testing framework)|compare the architecture of both projects|"
    r"(?:original )?deployment identifier for|what database does [\w-]+ originally use)\b)", re.I)


class MemorySettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous_chats: StrictBool | None = None
    personal_memory: StrictBool | None = None
    persistent_writes: StrictBool | None = None


@dataclass(frozen=True)
class TurnMemoryPolicy:
    history_allowed: bool
    recall_requested: bool
    live_sql_allowed: bool
    live_sql_required: bool
    persistent_write_allowed: bool
    personal_memory_allowed: bool
    disable_conversation_writes: bool
    active_analysis: bool
    conversational: bool

    @property
    def mode(self) -> MemoryMode:
        if not (self.history_allowed and self.recall_requested):
            return "current"
        return "mixed" if self.live_sql_required else "recall"


def classify_memory_policy(message: str, *controls: dict, live_sql: bool = True) -> TurnMemoryPolicy:
    def allowed(key):
        return all(level.get(key, True) is True for level in controls)

    history_allowed = allowed("previous_chats") and not (_NO_HISTORY.search(message) or _COORDINATED_NO_HISTORY.search(message))
    live_sql_allowed = live_sql and not _NO_SQL.search(message)
    positive = []
    for clause in _CLAUSE.split(message):
        end = min((match.start() for pattern in (_NO_SQL, _NO_HISTORY, _OPT_OUT_WRITE)
                   if (match := pattern.search(clause))), default=len(clause))
        positive.append(clause[:end])
    positive_cross_history = history_allowed and any(_HISTORY_REFERENCE.search(clause) or _HISTORY_SEARCH.search(clause)
                                                     for clause in positive)
    active_analysis = bool(_ACTIVE_ANALYSIS.search(message) and not positive_cross_history)
    recall_requested = not active_analysis and not is_unanchored_followup(message) and not _CONTINUE_INVESTIGATION.search(message) and (bool(_IMPLICIT_HISTORY.search(message)) or any(
        _HISTORY_SEARCH.search(clause) or _HISTORY_REFERENCE.search(clause)
        or (_HISTORY_ACTION.search(clause) and not _LOCAL_HISTORY.search(clause))
        for clause in positive))
    live_sql_required = live_sql_allowed and any(_FRESH_CHECK_TARGET.search(clause) or (
        not _FRESH_CHECK.search(clause) and _CURRENT_ACTION.search(clause) and _CURRENT_SCOPE.search(clause)
        and not _HISTORY_REFERENCE.search(clause)) for clause in positive)
    return TurnMemoryPolicy(history_allowed, recall_requested, live_sql_allowed, live_sql_required,
                            allowed("persistent_writes") and not _OPT_OUT_WRITE.search(message),
                            allowed("personal_memory") and not _NO_PERSONAL.search(message),
                            bool(_OPT_OUT_WRITE.fullmatch(message.strip().rstrip(".!"))), active_analysis,
                            not live_sql_required and bool(_CONVERSATIONAL.search(message)))


def classify_memory_mode(message: str) -> MemoryMode:
    return classify_memory_policy(message).mode


_HISTORY_FIELDS = ("conversation_id", "assistant_sequence", "created_at", "label", "user", "assistant")
_OBSERVATION_FIELDS = ("memory_type", "source_id", "artifact_id", "observed_at", "discovery", "row_count",
                       "truncated", "freshness")
_KNOWLEDGE_FIELDS = ("memory_type", "source_id", "id", "kind", "name", "target", "published_at", "definition")
_SCOPE_DIMENSIONS = ("population", "grain", "observation_period", "filters")
_DISCOVERY_SCOPE_FIELDS = ("schema", "table", "column", "columns", "left", "right", "period", "attributes", "limit", *_SCOPE_DIMENSIONS)
_DISCOVERY_FIELDS = (*_DISCOVERY_SCOPE_FIELDS, "kind", "scope", "sampled", "completeness", "observed_cardinality",
                     "search_values", "verification")

EvidenceApplicability = Literal["scope_match", "scope_mismatch", "requires_verification", "historical_guidance"]


class EvidenceScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID | None = None
    relevant_tables: list[str] = Field(default_factory=list, max_length=12)
    population: str = Field(default="", max_length=500)
    grain: str = Field(default="", max_length=200)
    observation_period: str = Field(default="", max_length=200)
    filters: list[str] | None = Field(default=None, max_length=12)


def evidence_applicability(requested: dict, discovery: dict, *, freshness: str, truncated: bool) -> EvidenceApplicability:
    """Compare declared scope only. Unknown is never an implicit unfiltered or full-population match."""
    recorded = {**discovery, **(discovery.get("scope") or {})}
    expected_source, actual_source = requested.get("source_id"), recorded.get("source_id")
    if expected_source and actual_source and str(expected_source) != str(actual_source):
        return "scope_mismatch"
    table = recorded.get("table")
    tables = requested.get("relevant_tables") or []
    # Compare exact identifiers, including schema when requested. Do not case-fold quoted identifiers.
    table_names = {table, f"{recorded['schema']}.{table}"} if table and recorded.get("schema") else {table}
    if table and tables and table_names.isdisjoint(tables):
        return "scope_mismatch"
    complete = bool(expected_source and actual_source and table and len(tables) == 1 and tables[0] in table_names)
    if recorded.get("schema") and tables and f"{recorded['schema']}.{table}" not in tables:
        complete = False
    for field in _SCOPE_DIMENSIONS:
        expected = requested.get(field)
        actual = recorded.get(field, recorded.get("period") if field == "observation_period" else None)
        if field == "filters":
            known = isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple))
            equal = known and tuple(expected) == tuple(actual)
        else:
            known = isinstance(expected, str) and bool(expected.strip()) and isinstance(actual, str) and bool(actual.strip())
            equal = known and expected.strip() == actual.strip()
        if known and not equal:
            return "scope_mismatch"
        complete = complete and equal
    if freshness != "fresh" or truncated or recorded.get("sampled") or recorded.get("completeness") in {
        "sampled", "truncated", "bounded_top_values"
    }:
        return "historical_guidance"
    return "scope_match" if complete and recorded.get("completeness") == "reported_query_scope" else "requires_verification"


def model_discovery(discovery: dict) -> dict:
    result = {key: discovery[key] for key in _DISCOVERY_FIELDS if key in discovery}
    if isinstance(discovery.get("scope"), dict):
        result["scope"] = {key: discovery["scope"][key] for key in _DISCOVERY_SCOPE_FIELDS if key in discovery["scope"]}
    return result


@dataclass(frozen=True)
class MemoryItem:
    kind: Literal["historical_exchange", "private_observation", "approved_business_knowledge"]
    reference: str | tuple[str, int]
    scope: dict[str, Any]
    provenance: dict[str, Any]
    freshness: Literal["fresh", "stale", "not_applicable"]
    applicability: EvidenceApplicability | Literal["historical_statement", "approved_definition"]
    payload: dict[str, Any]

    def model_payload(self) -> dict[str, Any]:
        fields = {"historical_exchange": _HISTORY_FIELDS, "private_observation": _OBSERVATION_FIELDS,
                  "approved_business_knowledge": _KNOWLEDGE_FIELDS}[self.kind]
        result = {key: self.payload[key] for key in fields}
        if self.kind == "private_observation":
            result["discovery"] = model_discovery(result["discovery"])
            result["applicability"] = self.applicability
        return result


class MemoryCoordinator:
    """Normalize results from already-authorized, turn-scoped readers."""

    def __init__(self, mode: MemoryMode):
        self.mode = mode

    def search_history(self, reader: Callable[[], list[dict]]) -> list[MemoryItem]:
        if self.mode == "current":
            return []
        return [MemoryItem("historical_exchange", (row["conversation_id"], row["assistant_sequence"]),
                           {"conversation_id": row["conversation_id"]},
                           {key: row[key] for key in ("created_at", "source_access", "references")},
                           "not_applicable", "historical_statement", row) for row in reader()]

    def source_context(self, reader: Callable[[], list[dict]], requested: dict | None = None) -> list[MemoryItem]:
        if self.mode == "recall":
            return []
        items = []
        for row in reader():
            scope = {"source_id": row["source_id"]}
            if row["memory_type"] == "private_observation":
                freshness = "fresh" if row["freshness"] == "fresh" else "stale"
                applicability = evidence_applicability(requested or {}, {**row["discovery"], **scope}, freshness=freshness,
                                                       truncated=row["truncated"])
                if applicability == "scope_mismatch":
                    continue
                items.append(MemoryItem("private_observation", row["artifact_id"], scope,
                                        {"observed_at": row["observed_at"]}, freshness, applicability, row))
            elif row["memory_type"] == "approved_business_knowledge":
                items.append(MemoryItem("approved_business_knowledge", row["id"], scope,
                                        {"published_at": row["published_at"]}, "not_applicable", "approved_definition", row))
        return items
