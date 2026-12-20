"""Store and search source metadata without reading records from the source."""
from __future__ import annotations

import hashlib
import json
import re
import time
from heapq import nlargest
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import case, func, insert, literal_column, or_, select, union_all
from sqlalchemy.exc import DBAPIError

from app.agent.embeddings import EmbeddingError, configured_embeddings
from app.connectors.base import ColumnMeta, ForeignKeyMeta, ObjectMeta
from app.connectors.query_service import restrict_catalog
from app.connectors.sqlite import sqlite_identifier
from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import CatalogDocument, CatalogEdge, CatalogObject, CatalogRevision, Source
from app.persistence.repositories import SourceRepository, utcnow

_SIMPLE = literal_column("'simple'::regconfig")


def normalized_words(value: str) -> str:
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def _trigrams(words: str) -> list[str]:
    padded = f"  {words}  "
    return sorted({padded[index:index + 3] for index in range(len(padded) - 2)})


def _current(session, source):
    return session.scalar(select(CatalogRevision).where(
        CatalogRevision.source_id == source.id, CatalogRevision.workspace_id == source.workspace_id,
        CatalogRevision.grant_epoch == source.grant_epoch,
    ).order_by(CatalogRevision.checked_at.desc(), CatalogRevision.id).limit(1))


def _fresh(revision, max_age):
    return revision is not None and revision.checked_at > utcnow() - timedelta(seconds=max_age)


def _set_deadline(session, deadline):
    milliseconds = int((deadline - time.monotonic()) * 1000)
    if milliseconds <= 0:
        raise AppError(ErrorCode.SQL_TIMEOUT, "catalog operation timed out")
    session.execute(select(func.set_config("statement_timeout", f"{milliseconds}ms", True)))


def _entries(payload):
    rows = []
    documents = []
    for obj in payload:
        object_id = uuid4()
        rows.append({"id": object_id, "payload": obj})
        names = ".".join(part for part in (obj["schema"], obj["name"]) if part)
        identifier = normalized_words(obj["name"])
        documents.append({"object_id": object_id, "kind": "table", "identifier": identifier,
                          "trigrams": _trigrams(identifier),
                          "search_text": normalized_words(" ".join((names, obj["comment"] or "")))})
        for column in obj["columns"]:
            identifier = normalized_words(column["name"])
            documents.append({"object_id": object_id, "kind": "column",
                "identifier": identifier, "trigrams": _trigrams(identifier),
                "search_text": normalized_words(" ".join((
                    column["name"], column["comment"] or "", column["native_type"])))})
    return rows, documents


def _edges(rows, revision_id):
    by_name = {(row["payload"]["schema"], row["payload"]["name"].casefold()): row["id"] for row in rows}
    edges = set()
    for row in rows:
        payload = row["payload"]
        for key in payload["foreign_keys"]:
            target = by_name.get((key["target_schema"] or payload["schema"], key["target_object"].casefold()))
            if target is not None and target != row["id"]:
                edges.add(tuple(sorted((row["id"], target))))
    return [{"revision_id": revision_id, "left_id": left, "right_id": right} for left, right in edges]


def _embed_documents(provider, documents, deadline, saved_embeddings=None):
    if provider is None:
        return
    saved_embeddings = saved_embeddings or {}
    dimension = len(next(iter(saved_embeddings.values()))) if saved_embeddings else None
    pending = []
    for document in documents:
        cached = saved_embeddings.get(document["search_text"][:1500])
        if cached is not None and len(cached) == dimension:
            document["embedding"] = cached
        else:
            pending.append(document)
    for start in range(0, len(pending), 64):
        group = pending[start:start + 64]
        # Remote indexing sends only the authorized metadata document for each object or column.
        vectors = provider.embed([document["search_text"][:1500] for document in group],
                                 timeout=min(10, deadline - time.monotonic()))
        dimension = dimension or len(vectors[0])
        if any(len(vector) != dimension for vector in vectors):
            raise EmbeddingError("catalog embedding dimensions changed during refresh")
        for document, vector in zip(group, vectors, strict=True):
            document["embedding"] = vector


def synchronize_catalog(session, registry, scope, source_id, deadline, *, refresh=False):
    resolved = registry.resolve(scope, source_id, session)
    source = resolved.source
    try:
        revision = _current(session, source)
        max_age = registry.settings.catalog_refresh_seconds
        if not refresh and _fresh(revision, max_age):
            return revision.id
        objects = restrict_catalog(resolved.connector.discover(deadline), source.column_policy)
    finally:
        resolved.connector.close()
    payload = sorted((asdict(obj) for obj in objects), key=lambda obj: (obj["schema"] or "", obj["name"]))
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    provider = configured_embeddings(registry.settings) if refresh else None
    model = provider.model if provider else None
    if revision is not None and fingerprint == revision.fingerprint and (model is None or model == revision.embedding_model):
        rows = documents = None
    else:
        rows, documents = _entries(payload)
        try:
            prior = {}
            if provider is not None and revision is not None and model == revision.embedding_model:
                _set_deadline(session, deadline)
                prior = {text[:1500]: embedding for text, embedding in session.execute(
                    select(CatalogDocument.search_text, CatalogDocument.embedding).join(
                        CatalogObject, CatalogObject.id == CatalogDocument.object_id)
                    .where(CatalogObject.revision_id == revision.id, CatalogDocument.embedding.is_not(None)))}
            _embed_documents(provider, documents, deadline, prior)
        except EmbeddingError as exc:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "catalog embedding refresh unavailable") from exc
    with transaction(session):
        _set_deadline(session, deadline)
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        if source.grant_epoch != resolved.grant_epoch:
            raise AppError(ErrorCode.CONFLICT, "source grant changed")
        revision = _current(session, source)
        if time.monotonic() >= deadline:
            raise AppError(ErrorCode.SQL_TIMEOUT, "catalog refresh timed out")
        if not refresh and _fresh(revision, max_age):
            return revision.id
        if revision is not None and fingerprint == revision.fingerprint and (model is None or model == revision.embedding_model):
            revision.checked_at = utcnow()
            return revision.id
        revision = CatalogRevision(source_id=source.id, workspace_id=source.workspace_id,
            grant_epoch=source.grant_epoch, fingerprint=fingerprint, embedding_model=model, checked_at=utcnow())
        session.add(revision)
        session.flush()
        if rows is None:
            raise AppError(ErrorCode.CONFLICT, "catalog changed during synchronization")
        if rows:
            session.execute(insert(CatalogObject), [{**row, "revision_id": revision.id} for row in rows])
            session.execute(insert(CatalogDocument), documents)
            edges = _edges(rows, revision.id)
            if edges:
                session.execute(insert(CatalogEdge), edges)
        return revision.id


def search_catalog(session, registry, scope, source_id, term, deadline, *,
                   concepts=(), on_access=None, expand_relationships=False):
    deadline = min(deadline, time.monotonic() + registry.settings.query_timeout_seconds)
    try:
        revision_id = synchronize_catalog(session, registry, scope, source_id, deadline)
        _set_deadline(session, deadline)
        return _search_index(session, registry, scope, source_id, revision_id, term, deadline,
                             concepts=concepts, on_access=on_access, expand_relationships=expand_relationships)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "57014":
            raise AppError(ErrorCode.SQL_TIMEOUT, "catalog operation timed out") from exc
        raise


def browse_catalog(session, registry, scope, source_id, deadline, *, offset, limit):
    revision_id = synchronize_catalog(session, registry, scope, source_id, deadline)
    _set_deadline(session, deadline)
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == source_id, Source.grant_epoch == CatalogRevision.grant_epoch,
    ).correlate(CatalogRevision).exists()
    revision = session.scalar(select(CatalogRevision).where(
        CatalogRevision.id == revision_id, CatalogRevision.source_id == source_id, authorized))
    if revision is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    rows = session.scalars(select(CatalogObject.payload).join(
        CatalogRevision, CatalogRevision.id == CatalogObject.revision_id).where(
        CatalogRevision.id == revision_id, authorized).order_by(
        CatalogObject.payload["schema"].as_string(), CatalogObject.payload["name"].as_string(),
        CatalogObject.id).offset(offset).limit(limit + 1)).all()
    return {"objects": rows[:limit], "checked_at": revision.checked_at, "revision_id": str(revision_id),
            "next_offset": offset + limit if len(rows) > limit else None}


def lookup_object(session, registry, scope, source_id, name, schema, deadline, *, on_access=None):
    deadline = min(deadline, time.monotonic() + registry.settings.query_timeout_seconds)
    revision_id = synchronize_catalog(session, registry, scope, source_id, deadline)
    _set_deadline(session, deadline)
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == source_id, Source.grant_epoch == CatalogRevision.grant_epoch,
    ).correlate(CatalogRevision).exists()
    name_column = func.translate(CatalogObject.payload["name"].as_string(),
                                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    statement = select(CatalogObject.payload, CatalogRevision.grant_epoch).join(
        CatalogRevision, CatalogRevision.id == CatalogObject.revision_id).where(
        CatalogRevision.id == revision_id, CatalogRevision.source_id == source_id, authorized,
        name_column == sqlite_identifier(name),
    )
    if schema is not None:
        statement = statement.where(CatalogObject.payload["schema"].as_string() == schema)
    rows = session.execute(statement.limit(2)).all()
    if len(rows) != 1:
        raise AppError(ErrorCode.NOT_FOUND, "table not found")
    payload, epoch = rows[0]
    if on_access is not None:
        on_access(source_id, epoch)
    return ObjectMeta(payload["name"], payload["schema"], payload["kind"],
                      tuple(ColumnMeta(**column) for column in payload["columns"]),
                      tuple(payload["primary_key"]),
                      tuple(ForeignKeyMeta(columns=tuple(edge["columns"]), target_object=edge["target_object"],
                                           target_columns=tuple(edge["target_columns"]), name=edge["name"],
                                           target_schema=edge["target_schema"]) for edge in payload["foreign_keys"]),
                      payload["comment"])


def _search_index(session, registry, scope, source_id, revision_id, term, deadline, *,
                  concepts, on_access, expand_relationships):
    max_objects = registry.settings.model_context_max_objects
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        CatalogRevision.source_id == source_id,
        CatalogRevision.source_id == Source.id,
        CatalogRevision.grant_epoch == Source.grant_epoch,
    ).correlate(CatalogRevision).exists()
    base = select(CatalogObject).join(CatalogRevision, CatalogRevision.id == CatalogObject.revision_id
                                    ).where(CatalogRevision.id == revision_id, authorized)
    revision = session.get(CatalogRevision, revision_id)
    if revision is None:
        raise AppError(ErrorCode.NOT_FOUND, "catalog revision unavailable")
    if on_access is not None:
        on_access(source_id, revision.grant_epoch)
    searches = list(dict.fromkeys(filter(None, map(normalized_words, concepts or [term]))))
    if not searches:
        rows = session.scalars(base.order_by(CatalogObject.payload["name"].as_string()).limit(max_objects))
        return [row.payload for row in rows]
    candidates = {}
    concept_leaders = []
    vector = func.to_tsvector(_SIMPLE, CatalogDocument.search_text)
    provider = configured_embeddings(registry.settings)
    try:
        embeddings = provider.embed(searches, timeout=min(5, deadline - time.monotonic())
            ) if provider and revision and revision.embedding_model == provider.model else [None] * len(searches)
    except EmbeddingError:
        embeddings = [None] * len(searches)
    for search, query_embedding in zip(searches, embeddings, strict=True):
        query = func.plainto_tsquery(_SIMPLE, search)
        exact = or_(CatalogDocument.identifier == search,
                    func.replace(CatalogDocument.identifier, " ", "") == search.replace(" ", ""))
        prefix = func.strpos(CatalogDocument.identifier, search) == 1
        contains = func.strpos(CatalogDocument.identifier, search) > 0
        grams = _trigrams(search)
        indexed_grams = func.unnest(CatalogDocument.trigrams).table_valued("gram").render_derived()
        shared_grams = select(func.count()).select_from(indexed_grams).where(
            indexed_grams.c.gram.in_(grams)).correlate(CatalogDocument).scalar_subquery()
        similarity = 2.0 * shared_grams / (len(grams) + func.cardinality(CatalogDocument.trigrams))
        fuzzy = CatalogDocument.trigrams.overlap(grams) & (similarity >= 0.5) if len(search) >= 5 else False
        score = case((exact, 10), (prefix, 5), (contains, 2), else_=0) + func.ts_rank_cd(vector, query) + similarity
        best = {}
        lexical_candidates = {}
        for kind in ("table", "column"):
            _set_deadline(session, deadline)
            hits = session.execute(base.with_only_columns(CatalogObject.id, func.max(score).label("score"))
                .join(CatalogDocument, CatalogDocument.object_id == CatalogObject.id)
                .where(CatalogDocument.kind == kind, or_(exact, contains, vector.op("@@")(query), fuzzy))
                .group_by(CatalogObject.id).order_by(func.max(score).desc(), CatalogObject.id).limit(max_objects))
            for rank, (object_id, relevance) in enumerate(hits, start=1):
                best[object_id] = max(best.get(object_id, 0), relevance)
                lexical_candidates[object_id] = lexical_candidates.get(object_id, 0.0) + 1 / (60 + rank)
            if query_embedding is not None:
                _set_deadline(session, deadline)
                semantic = {}
                rows = session.execute(base.with_only_columns(CatalogObject.id, CatalogDocument.embedding)
                    .join(CatalogDocument, CatalogDocument.object_id == CatalogObject.id)
                    .where(CatalogDocument.kind == kind, CatalogDocument.embedding.is_not(None))
                    .execution_options(yield_per=200))
                for object_id, embedding in rows:
                    if len(embedding) == len(query_embedding):
                        similarity_value = sum(value * weight for value, weight in zip(embedding, query_embedding))
                        if similarity_value > 0:
                            semantic[object_id] = max(similarity_value, semantic.get(object_id, 0))
                for rank, object_id in enumerate(nlargest(max_objects, semantic, key=semantic.get), start=1):
                    best[object_id] = max(best.get(object_id, 0), semantic[object_id])
                    candidates[object_id] = candidates.get(object_id, 0.0) + 1 / (60 + rank)
        # A direct identifier hit makes weak spelling matches unnecessary for
        # this concept. Preserve separate column ranking and embedding hits.
        direct_match = any(relevance >= 2 for relevance in best.values())
        for object_id, rank_score in lexical_candidates.items():
            if not direct_match or best[object_id] >= 2:
                candidates[object_id] = candidates.get(object_id, 0.0) + rank_score
        if best:
            concept_leaders.append(max(best, key=best.get))
    ranked = sorted(candidates, key=lambda object_id: -candidates[object_id])
    ids = list(dict.fromkeys([*concept_leaders, *ranked]))[:max_objects]
    _set_deadline(session, deadline)
    if expand_relationships and ids and len(ids) < max_objects:
        cap = min(registry.settings.metadata_expansions_per_call, max_objects - len(ids))
        ids += _related_indexes(session, base, revision_id, ids, cap)
        _set_deadline(session, deadline)
    matches = {obj.id: obj.payload for obj in session.scalars(base.where(CatalogObject.id.in_(ids)))}
    return [matches[object_id] for object_id in ids if object_id in matches]


def _related_indexes(session, base, revision_id, seeds, cap):
    """Explore only the indexed neighbors of the top matches, to depth two."""
    visited = set(seeds)
    frontier = seeds[:4]
    additions = []
    for _ in range(2):
        out = CatalogEdge.revision_id == revision_id
        neighbors = union_all(select(CatalogEdge.right_id).where(out, CatalogEdge.left_id.in_(frontier)),
                              select(CatalogEdge.left_id).where(out, CatalogEdge.right_id.in_(frontier)))
        frontier = list(session.scalars(base.with_only_columns(CatalogObject.id)
            .where(CatalogObject.id.in_(neighbors), CatalogObject.id.not_in(visited))
            .order_by(CatalogObject.payload["schema"].as_string(), CatalogObject.payload["name"].as_string())
            .limit(cap - len(additions))))
        additions.extend(frontier)
        if not frontier or len(additions) == cap:
            break
        visited.update(frontier)
    return additions
