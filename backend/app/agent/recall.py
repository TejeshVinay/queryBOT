"""Read-only recall from the canonical, private conversation transcript."""

from __future__ import annotations

import re
from itertools import product
from datetime import date, datetime, time, timezone
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, case, func, literal_column, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.contracts.scope import RequestScope
from app.persistence.models import Conversation, ConversationMessage, Membership
from app.persistence.repositories import SourceRepository

_REFERENCE_KIND = "recall_exchange"
_MAX_PROVENANCE_ENTRIES = 256
_MAX_REFERENCE_DEPTH = 32
_MAX_DB_INT = 2_147_483_647
_EXCERPT_BYTES = 640
_BATCH_SIZE = 48
_CANDIDATE_LIMIT = 2_048


class RecallBudgetExceeded(Exception):
    """A bounded search did not establish absence of a match."""

_Exchange = tuple[UUID, int]
_Grant = tuple[UUID, int]
_IDENTIFIER_PART = r"[A-Za-z_][A-Za-z0-9_$#]*"
_QUERY_TOKEN = re.compile(rf'(?:"{_IDENTIFIER_PART}"|{_IDENTIFIER_PART})'
                          rf'(?:\.(?:"{_IDENTIFIER_PART}"|{_IDENTIFIER_PART}))*')


class RecallArguments(BaseModel):
    """Dates filter exchange completion in UTC and include both endpoint dates."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: Literal["recent", "topic"] = "topic"
    query: str = Field(default="", max_length=300)
    date_from: date | None = None
    date_to: date | None = None
    limit: int = Field(default=5, ge=1, le=5, strict=True)
    exchanges_per_conversation: int = Field(default=1, ge=1, le=2, strict=True)

    @field_validator("query")
    @classmethod
    def _valid_query(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("query cannot contain NUL")
        return value

    @model_validator(mode="after")
    def _ordered_dates(self) -> RecallArguments:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not follow date_to")
        return self


def _member(session: Session, scope: RequestScope) -> bool:
    return session.scalar(select(Membership.id).where(
        Membership.workspace_id == scope.workspace_id, Membership.user_id == scope.user_id,
    )) is not None


def _pair_query(scope: RequestScope, question, answer):
    # The repository writes consecutive user/assistant rows as one completed exchange.
    # Never borrow a user row across a gap, internal row, or unrelated answer.
    return (
        select(answer.conversation_id, answer.sequence, answer.created_at,
               question.content.label("question"), answer.content.label("answer"),
               question.source_access.label("question_access"), answer.source_access.label("answer_access"))
        .select_from(Conversation)
        .join(Membership, and_(Membership.workspace_id == Conversation.workspace_id,
                               Membership.user_id == Conversation.user_id))
        .join(answer, answer.conversation_id == Conversation.id)
        .join(question, and_(question.conversation_id == answer.conversation_id,
                             question.sequence == answer.sequence - 1))
        .where(Conversation.workspace_id == scope.workspace_id, Conversation.user_id == scope.user_id,
               question.role == "user", answer.role == "assistant", answer.source_access.is_not(None),
               question.content.bool_op("~")(r"[^[:space:]]"),
               answer.content.bool_op("~")(r"[^[:space:]]"))
    )


def _uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str) and len(value) <= 36:
        return UUID(value)
    raise ValueError("invalid provenance UUID")


def _exchange_ref(entry: object) -> _Exchange:
    if not isinstance(entry, dict):
        raise ValueError("invalid recall reference")
    keys = {"conversation_id", "assistant_sequence"}
    if "kind" in entry:
        if entry["kind"] != _REFERENCE_KIND:
            raise ValueError("unknown recall reference type")
        keys.add("kind")
    sequence = entry.get("assistant_sequence")
    if entry.keys() != keys or type(sequence) is not int or not 1 <= sequence <= _MAX_DB_INT:
        raise ValueError("invalid recall reference")
    return _uuid(entry["conversation_id"]), sequence


def _pair_dependencies(question_access, answer_access) -> tuple[set[_Grant], set[_Exchange], list[dict]]:
    # User rows currently carry NULL. A recorded value, if present, still belongs to the pair.
    grants, refs, evidence = set(), set(), []
    for entries in ([] if question_access is None else question_access, answer_access):
        if not isinstance(entries, list) or len(entries) > _MAX_PROVENANCE_ENTRIES:
            raise ValueError("unknown or invalid pair provenance")
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("invalid pair provenance")
            if entry.get("kind") == _REFERENCE_KIND:
                refs.add(_exchange_ref(entry))
            elif entry.get("kind") in {"query_evidence", "analysis_evidence", "memory_fact", "source_note"}:
                evidence.append(entry)
            else:
                epoch = entry.get("grant_epoch")
                if entry.keys() != {"source_id", "grant_epoch"} or type(epoch) is not int or not 1 <= epoch <= _MAX_DB_INT:
                    raise ValueError("invalid source grant dependency")
                grants.add((_uuid(entry["source_id"]), epoch))
    return grants, refs, evidence


def _grant_records(grants: set[_Grant]) -> list[dict]:
    return [{"source_id": str(source_id), "grant_epoch": epoch} for source_id, epoch in sorted(grants)]


def _ref_record(exchange: _Exchange) -> dict:
    return {"kind": _REFERENCE_KIND, "conversation_id": str(exchange[0]), "assistant_sequence": exchange[1]}


def _visible_lineage(
    session: Session, scope: RequestScope, roots: set[_Exchange], *, known_pair=None, memory_allowed=None,
    allow_superseded=False,
) -> tuple[list[dict], set[_Exchange]] | None:
    """Validate the canonical graph, rejecting missing pairs, bad entries and cycles."""
    complete: set[_Exchange] = set()
    visiting: set[_Exchange] = set()
    grants: set[_Grant] = set()
    question, answer = aliased(ConversationMessage), aliased(ConversationMessage)
    pair_query = _pair_query(scope, question, answer).with_only_columns(question.source_access, answer.source_access)

    def visit(key: _Exchange, depth: int) -> None:
        if depth > _MAX_REFERENCE_DEPTH or key in visiting:
            raise ValueError("recall lineage is cyclic or too deep")
        if key in complete:
            return
        if len(complete) + len(visiting) >= _MAX_PROVENANCE_ENTRIES:
            raise ValueError("recall lineage is too large")
        visiting.add(key)
        if known_pair is not None and key == known_pair[0]:
            access = known_pair[1]
        else:
            access = session.execute(pair_query.where(
                answer.conversation_id == key[0], answer.sequence == key[1],
            )).one_or_none()
        if access is None:
            raise ValueError("referenced exchange is unavailable")
        pair_grants, refs, evidence = _pair_dependencies(*access)
        if memory_allowed is not None and not memory_allowed(evidence):
            raise ValueError("referenced exchange memory is disabled")
        if evidence and not SourceRepository.dependencies_visible(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, source_access=evidence, allow_superseded=allow_superseded):
            raise ValueError("referenced exchange evidence is unavailable")
        grants.update(pair_grants)
        if len(grants) > _MAX_PROVENANCE_ENTRIES:
            raise ValueError("recall lineage has too many grants")
        for ref in sorted(refs):
            visit(ref, depth + 1)
        visiting.remove(key)
        complete.add(key)

    try:
        for root in sorted(roots):
            visit(root, 1)
    except ValueError:
        return None
    dependencies = _grant_records(grants)
    if not SourceRepository.dependencies_visible(
        session, workspace_id=scope.workspace_id, user_id=scope.user_id, source_access=dependencies,
    ):
        return None
    return dependencies, complete


def references_visible(session: Session, scope: RequestScope, refs: object, *, memory_allowed=None,
                       allow_superseded=False) -> bool:
    """Recheck live membership and every referenced original pair against current source grants.

    Accept one reference or a list. Each reference is ``conversation_id`` and
    ``assistant_sequence``, optionally tagged with ``kind: recall_exchange``. Use
    an empty list to represent no references; malformed input fails closed.
    """
    if isinstance(refs, dict):
        refs = [refs]
    if not isinstance(refs, list) or len(refs) > _MAX_PROVENANCE_ENTRIES:
        return False
    try:
        roots = {_exchange_ref(entry) for entry in refs}
    except ValueError:
        return False
    with session.no_autoflush:
        return _member(session, scope) and _visible_lineage(session, scope, roots, memory_allowed=memory_allowed,
                                                           allow_superseded=allow_superseded) is not None


def _identifier_pattern(identifier: str, *, postgres: bool) -> str:
    # Bind patterns as values, and build only from parsed identifier characters.
    # Qualifiers are exact; a plain table/column token can occur after a qualifier.
    token = "[[:alnum:]_$#]" if postgres else r"[\w$#]"
    extra_left = ""
    if "." in identifier:
        # A preceding component may have quotes on either side of the dot.
        extra_left = "".join(rf"(?<!{token}{left}[.]{right})" for left in ('', '"') for right in ('', '"'))
    expr = r'"?[.]"?'.join(re.escape(part) for part in identifier.split("."))
    return rf'(?<!{token}){extra_left}{expr}(?!{token}|"?[.]"?{token})'


_TERM_GROUPS = (
    ("duplicate remittances", "repeated payments", "duplicate payments"),
    ("delayed shipments", "late deliveries"),
    ("customer attrition", "customer churn"),
    ("vendor", "supplier"),
    ("operating costs", "operating expenses", "opex"),
    ("cursor pagination", "cursor based pagination", "cursor-based pagination", "keyset pagination"),
    ("sla", "service level agreement", "service-level agreement"),
    ("mttr", "mean time to recovery"),
    ("k8s", "kubernetes"),
    ("qrr", "quarterly recurring revenue"),
    ("vendor bills", "supplier invoices"),
    ("sales after deductions", "net sales", "net revenue"),
    ("partition reprocessing", "partition backfill", "backfills partitions"),
)
_TERM_ALIASES = {term: group for group in _TERM_GROUPS for term in group}
_TERM_ALIASES['concurrency bug'] = ('race condition',)
_TERM_PATTERN = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, sorted(_TERM_ALIASES, key=len, reverse=True)))
                           + r")(?![\w-])", re.I)
_ANCHORED_PROMPTS = (
    re.compile(r"did we discuss (.+?)\?", re.I),
    re.compile(r"(?:recall|recap) (?:our (?:previous )?discussion about |the (?:previous|earlier) (?:conversation|discussion) about |the )?(.+?)[?.!]?$", re.I),
    re.compile(r"what did we (?:decide about|name|call) (?:the |our )?(.+?)\?", re.I),
    re.compile(r"what was our (?:concern|decision|discussion) (?:about|regarding) (.+?)\?", re.I),
)


def early_recall_query(message: str) -> str | None:
    """Accept simple anchored requests, not instructions with date/exact constraints."""
    message = message.strip()
    if len(message) > 180 or re.search(r"\b(?:on|before|after|between|from|yesterday|today|last|exact|only|without|instead|except|not)\b|\d{4}-\d{2}-\d{2}", message, re.I):
        return None
    for pattern in _ANCHORED_PROMPTS:
        if match := pattern.fullmatch(message):
            query = match[1].strip()
            if (re.fullmatch(r"[\w \-.#$\"]+", query) and len(query.split()) >= 2
                    and not re.search(r"\b(?:previous|earlier|other|that|this|those|it|conversations?|chats?)\b", query, re.I)):
                return query
    return None


def _topic_alternatives(query):
    """Small domain glossary; preserve all unrelated query terms as AND anchors."""
    hits = list(_TERM_PATTERN.finditer(query))
    if not hits or len(hits) > 2:
        return []
    if any(hit[0].lower() == 'concurrency bug' for hit in hits) and not re.search(r'\b(?:queue|worker|consumer|thread|process)\b', query, re.I):
        return []
    variants = []
    for replacements in product(*[tuple(dict.fromkeys((hit[0], *_TERM_ALIASES[hit[0].lower()]))) for hit in hits]):
        chunks, cursor = [], 0
        for hit, replacement in zip(hits, replacements):
            chunks += [query[cursor:hit.start()], replacement]
            cursor = hit.end()
        candidate = "".join([*chunks, query[cursor:]])
        if candidate.casefold() != query.casefold() and candidate not in variants:
            variants.append(candidate)
    return variants[:8]


def _topic_query(statement, query: str, question, answer):
    tokens = _QUERY_TOKEN.findall(query)
    def explicit(token: str) -> bool:
        return any(c in token for c in '._$#"')

    identifiers = list(dict.fromkeys(token.replace('"', "").lower() for token in tokens if explicit(token)))
    explicit_identifiers = bool(identifiers)
    if not identifiers and _QUERY_TOKEN.fullmatch(query):
        identifiers = [query.lower()]
    exact = []
    for identifier in identifiers:
        pattern = _identifier_pattern(identifier, postgres=True)
        exact.append(or_(question.content.bool_op("~*")(pattern), answer.content.bool_op("~*")(pattern)))
    required = and_(*exact) if exact else None
    english = literal_column("'english'::regconfig")
    document = func.to_tsvector(english, question.content + "\n" + answer.content)
    residual = _QUERY_TOKEN.sub(lambda match: " " if explicit(match[0]) else match[0], query)
    topic = func.plainto_tsquery(english, residual if explicit_identifiers else query)
    matches = document.bool_op("@@")(topic)
    rank = func.ts_rank_cd(document, topic)
    alternatives = _topic_alternatives(query) if not explicit_identifiers else []
    expanded = [document.bool_op("@@")(func.plainto_tsquery(english, alternative)) for alternative in alternatives]
    if explicit_identifiers:
        # Exact identifiers are authoritative. Match any additional topic terms
        # independently, rather than asking FTS to interpret dotted/quoted names.
        statement = statement.where(required, or_(func.numnode(topic) == 0, matches)).order_by(rank.desc())
    elif required is not None:
        statement = statement.where(or_(required, matches, *expanded)).order_by(
            case((required, 1), else_=0).desc(), rank.desc(),
        )
    else:
        statement = statement.where(or_(matches, *expanded)).order_by(rank.desc())
    return statement, identifiers, [*tokens, *(word for item in alternatives for word in _QUERY_TOKEN.findall(item))]


def _excerpt(value: str, patterns: list[re.Pattern], max_bytes: int = _EXCERPT_BYTES) -> str:
    if len(value.encode("utf-8")) <= max_bytes:
        return value
    hit = next((match for pattern in patterns if (match := pattern.search(value))), None)
    start = max(0, hit.start() - 32) if hit else 0
    prefix = "…" if start else ""
    # Slicing by character count before encoding also bounds temporary excerpt bytes.
    excerpt = value[start:start + max_bytes].encode("utf-8")
    budget = max_bytes - len(prefix.encode("utf-8")) - 3
    return prefix + excerpt[:budget].decode("utf-8", errors="ignore").rstrip() + "…"


def citation_labels(session: Session, scope: RequestScope, citations: list[dict], dependencies: list[dict]) -> list[dict]:
    """Project direct citations after the caller has revalidated the entire answer lineage."""
    try:
        allowed = {_exchange_ref(entry) for entry in dependencies if entry.get("kind") == _REFERENCE_KIND}
        keys = list(dict.fromkeys(_exchange_ref(entry) for entry in citations[:_MAX_PROVENANCE_ENTRIES]))
    except (TypeError, ValueError):
        return []
    keys = [key for key in keys if key in allowed]
    if not keys:
        return []
    question, answer = aliased(ConversationMessage), aliased(ConversationMessage)
    statement = _pair_query(scope, question, answer).with_only_columns(
        answer.conversation_id, answer.sequence, answer.created_at, question.content).where(
        tuple_(answer.conversation_id, answer.sequence).in_(keys))
    labels = {(chat, seq): {"conversation_id": str(chat), "assistant_sequence": seq,
                            "created_at": created.isoformat(), "label": _excerpt(" ".join(text.split()), [], 100)}
              for chat, seq, created, text in session.execute(statement)}
    return [labels[key] for key in keys if key in labels]


def search_current_exchanges(session: Session, scope: RequestScope, conversation_id: UUID,
                             query: str, before: int):
    """Rank indexed message hits, then fetch their original paired context."""
    tokens = list(dict.fromkeys(token.lower() for token in _QUERY_TOKEN.findall(query)
                                if 4 <= len(token) <= 80))
    tokens = sorted(tokens, key=lambda token: (not any(c in token for c in '._$#"'), -len(token)))[:16]
    if not tokens:
        return []
    english = literal_column("'english'::regconfig")
    topic = func.websearch_to_tsquery(english, " OR ".join(f'"{token.replace(chr(34), "")}"' for token in tokens))
    message = ConversationMessage
    vector = func.to_tsvector(english, message.content)
    sequence = case((message.role == "user", message.sequence + 1), else_=message.sequence)
    rank = func.ts_rank_cd(vector, topic)
    candidates = (select(sequence.label("sequence"), func.max(rank).label("rank"))
                  .select_from(message).join(Conversation, Conversation.id == message.conversation_id)
                  .where(Conversation.id == conversation_id, Conversation.workspace_id == scope.workspace_id,
                         Conversation.user_id == scope.user_id, message.role.in_(("user", "assistant")),
                         message.memory_command.is_(False), message.sequence < before, sequence < before, vector.bool_op("@@")(topic))
                  .group_by(sequence).order_by(func.max(rank).desc(), sequence.desc()).limit(32).subquery())
    question, answer = aliased(message), aliased(message)
    statement = (_pair_query(scope, question, answer).join(candidates, candidates.c.sequence == answer.sequence)
                 .where(answer.conversation_id == conversation_id, question.memory_command.is_(False), answer.memory_command.is_(False))
                 .order_by(candidates.c.rank.desc(), answer.sequence.desc()))
    patterns = [re.compile(re.escape(token.strip('"')), re.I) for token in tokens]
    return [(row.sequence, _excerpt(row.question, patterns), _excerpt(row.answer, patterns),
             [*(row.question_access or []), *row.answer_access]) for row in session.execute(statement)]


def recall_search_identity(args: RecallArguments) -> dict:
    recent = args.mode == 'recent' or not args.query
    return {"mode": "recent" if recent else "topic", "query": "" if recent else " ".join(args.query.lower().split()),
            "date_from": args.date_from.isoformat() if args.date_from else None,
            "date_to": args.date_to.isoformat() if args.date_to else None}


def search_exchanges(
    session: Session, scope: RequestScope, current_conversation_id: UUID, args: RecallArguments,
    *, deadline: float | None = None, memory_allowed=None,
) -> list[dict]:
    """Find bounded, matched user/assistant pairs without consulting source databases.

    ``references`` contains the direct exchange followed by its inherited references;
    ``source_access`` contains the union of live-validated source grant dependencies.
    Both are for server-side propagation, not instructions or evidence of current facts.
    """
    question, answer = aliased(ConversationMessage), aliased(ConversationMessage)
    statement = _pair_query(scope, question, answer).where(answer.conversation_id != current_conversation_id,
        question.memory_command.is_(False), answer.memory_command.is_(False))
    if args.date_from:
        statement = statement.where(answer.created_at >= datetime.combine(args.date_from, time.min, timezone.utc))
    if args.date_to:
        statement = statement.where(answer.created_at <= datetime.combine(args.date_to, time.max, timezone.utc))

    patterns = []
    if args.mode != "recent" and args.query:
        statement, identifiers, tokens = _topic_query(statement, args.query, question, answer)
        patterns = [re.compile(_identifier_pattern(token, postgres=False), re.I) for token in identifiers]
        patterns += [re.compile(re.escape(token), re.I) for token in tokens if len(token) >= 4]
    statement = statement.order_by(answer.created_at.desc(), answer.conversation_id, answer.sequence.desc())

    result: list[dict] = []
    counts: dict[UUID, int] = {}
    with session.no_autoflush:
        rows = session.execute(statement.limit(_CANDIDATE_LIMIT + 1).execution_options(yield_per=_BATCH_SIZE))
        try:
            for index, row in enumerate(rows):
                if index == _CANDIDATE_LIMIT or (deadline is not None and monotonic() >= deadline):
                    if not result:
                        raise RecallBudgetExceeded
                    break
                conversation_id, sequence = key = (row.conversation_id, row.sequence)
                count = counts.get(conversation_id, 0)
                if count >= args.exchanges_per_conversation or (not count and len(counts) >= args.limit):
                    continue
                if not row.question.strip() or not row.answer.strip():
                    continue
                lineage = _visible_lineage(session, scope, {key}, known_pair=(key, (row.question_access, row.answer_access)),
                                           memory_allowed=memory_allowed)
                if lineage is None:
                    continue
                grants, refs = lineage
                result.append({
                    "conversation_id": str(conversation_id), "assistant_sequence": sequence,
                    "created_at": row.created_at.isoformat(),
                    "label": _excerpt(" ".join(row.question.split()), [], 100),
                    "user": _excerpt(row.question, patterns), "assistant": _excerpt(row.answer, patterns),
                    "source_access": grants, "references": [_ref_record(key), *map(_ref_record, sorted(refs - {key}))],
                })
                counts[conversation_id] = count + 1
                if len(result) == args.limit * args.exchanges_per_conversation:
                    break
        finally:
            rows.close()
        return result if result and _member(session, scope) else []
