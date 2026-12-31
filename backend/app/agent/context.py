"""Estimate model input and discard whole older rounds when space is limited.

The fallback token estimate is adapted from DB-GPT's ContextBudgetTracker
in dbgpt/agent/core/context/budget.py. See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import json
import math

_EVIDENCE_LABELS = ("source_id", "applicability", "freshness", "observed_at", "as_of", "cache_hit")
_RECALL_REFERENCE = ("conversation_id", "assistant_sequence", "created_at", "label")


def estimate_tokens(value: object) -> int:
    content = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return math.ceil(sum(1 if ord(char) > 127 else 0.25 for char in content))


def compact_observation(message: dict, max_tokens: int) -> dict:
    """Keep evidence identifiers and structured metadata while dropping large row previews."""
    try:
        value = json.loads(message.get("content", ""))
    except (ValueError, TypeError):
        return {**message, "content": "Earlier observation compacted."}
    if isinstance(value, dict):
        retained = {key: value[key] for key in ("artifact_id", "analysis_artifact_id", "columns", "sql", "row_count",
                    "materialized_row_count", "truncated", "analysis", "status", "error", "code", "dataset_manifest",
                     "scope", "operation", "summary", "column_summary", "available_sections", "rule_proposal", "result_omitted", *_EVIDENCE_LABELS) if key in value}
        if isinstance(value.get("rows"), list):
            retained["rows"] = value["rows"][:2]
            retained["preview_truncated"] = len(value["rows"]) > 2 or value.get("preview_truncated", False)
        retained["context_compacted"] = True
        if estimate_tokens(retained) > max_tokens:
            retained.pop("rows", None)
            retained.pop("sql", None)
            retained["preview_truncated"] = True
        if estimate_tokens(retained) > max_tokens:
            retained = {key: retained[key] for key in ("artifact_id", "analysis_artifact_id", "row_count", "truncated", "context_compacted", "error", "code", "operation", "available_sections", "status", *_EVIDENCE_LABELS) if key in retained}
    elif isinstance(value, list):
        retained = []
        for item in value:
            if isinstance(item, dict):
                if all(key in item for key in (*_RECALL_REFERENCE, "user", "assistant")):
                    entry = {**{key: item[key] for key in _RECALL_REFERENCE}, "context_compacted": True}
                    for length in (240, 100, 40, 12, 1):
                        entry.update(user=item["user"][:length], assistant=item["assistant"][:length])
                        if estimate_tokens([*retained, entry]) <= max_tokens:
                            break
                    else:
                        if not retained:
                            retained.append({"recall_status": "clipped"})
                        break
                    retained.append(entry)
                    continue
                entry = {key: item[key] for key in ("id", "name", "schema", "table", "artifact_id", "kind",
                         "alias", "display_name", "description", "discovery", "primary_key", "recall_status", *_EVIDENCE_LABELS) if key in item}
                if "columns" in item:
                    entry["columns"] = [{key: column[key] for key in ("name", "logical_type", "nullable") if key in column}
                                        if isinstance(column, dict) else column for column in item["columns"]]
                    while entry["columns"] and estimate_tokens([*retained, entry]) > max_tokens:
                        entry["columns"].pop()
                        entry["columns_truncated"] = True
                if estimate_tokens([*retained, entry]) > max_tokens and "artifact_id" in entry:
                    entry.pop("discovery", None)
                    entry.pop("columns", None)
                if estimate_tokens([*retained, entry]) > max_tokens:
                    break
                retained.append(entry)
    else:
        retained = {"context_compacted": True}
    return {**message, "content": json.dumps(retained, ensure_ascii=False, separators=(",", ":"))}


def fit_context(messages: list[dict], tools: list[dict], input_budget: int, *,
                evidence_refs: list[dict] | None = None) -> tuple[list[dict], int, int] | None:
    """Keep system instructions and the latest user round including its tool replies."""
    latest_batch = max((index for index, message in enumerate(messages) if message.get("tool_calls")), default=-1)
    compacted_early = 0
    messages = list(messages)
    for index in range(latest_batch):
        message = messages[index]
        if message.get("role") != "tool" or estimate_tokens(message) <= 400:
            continue
        try:
            value = json.loads(message.get("content", ""))
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict) and (value.get("artifact_id") or value.get("analysis_artifact_id")):
            messages[index] = compact_observation(message, 400)
            compacted_early += 1
    remaining = input_budget - estimate_tokens(tools) - 3
    system = [message for message in messages if message.get("role") == "system"]
    remaining -= sum(estimate_tokens(message) + 4 for message in system)
    rounds: list[list[dict]] = [[]]
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue
        if role == "user" and rounds[-1]:
            rounds.append([])
        rounds[-1].append(message)
    start = len(rounds)
    for index in range(len(rounds) - 1, -1, -1):
        cost = sum(estimate_tokens(message) + 4 for message in rounds[index])
        if cost > remaining:
            break
        remaining -= cost
        start = index
    if start == len(rounds):
        # Keep the entire tool-call protocol, compacting earlier observations before
        # removing old call/reply batches. The objective is never removed.
        current = list(rounds[-1])
        compacted = 0
        references = []
        for index, message in enumerate(current):
            if message.get("role") == "tool" and estimate_tokens(message) > 400:
                current[index] = compact_observation(message, 400)
                compacted += 1
        while sum(estimate_tokens(message) + 4 for message in current) > remaining:
            first = next((index for index, message in enumerate(current) if message.get("tool_calls")), None)
            if first is None:
                return None
            last = first + 1
            while last < len(current) and current[last].get("role") == "tool":
                last += 1
            if last == len(current):
                return None
            for message in current[first + 1:last]:
                try:
                    observation = json.loads(message["content"])
                except (ValueError, TypeError):
                    continue
                if isinstance(observation, dict):
                    references.extend({key: observation[key]} for key in ("artifact_id", "analysis_artifact_id") if key in observation)
            del current[first:last]
        note = {"role": "assistant", "content": "Earlier observations compacted; original evidence references: " + json.dumps(references)}
        if references and sum(estimate_tokens(message) + 4 for message in [note, *current]) <= remaining:
            current.insert(0, note)
        return system + current, max(compacted + compacted_early, len(messages) - len(system) - len(current)), 0
    recent = [message for round_ in rounds[start:] for message in round_]
    omitted = len(messages) - len(system) - len(recent)
    compact = None
    candidates = []
    if omitted and evidence_refs:
        reserve = min(remaining, input_budget // 16)
        for reference in evidence_refs:
            records = [*candidates, reference]
            content = {"role": "assistant", "content": "Saved evidence references from earlier in this conversation. "
                       "Use inspect_result to verify details. " + json.dumps(records, separators=(",", ":"))}
            if estimate_tokens(content) + 4 > reserve:
                break
            candidates = records
            compact = content
    selected = system + ([compact] if compact is not None and omitted else []) + recent
    return selected, max(omitted, compacted_early), len(candidates)
