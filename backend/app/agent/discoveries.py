"""Evidence-backed discovery memory over the authorized query artifact store."""
from datetime import timedelta
import hashlib
import json

from sqlalchemy import func, select

from app.persistence.models import CatalogRevision, QueryArtifact
from app.persistence.repositories import QueryArtifactRepository, utcnow


def catalog_revision(session, source_id, epoch):
    return session.scalar(select(CatalogRevision.id).where(CatalogRevision.source_id == source_id,
        CatalogRevision.grant_epoch == epoch).order_by(CatalogRevision.checked_at.desc()).limit(1))


def discovery_metadata(session, scope, source_id, epoch, sql, parameters, analysis, truncated, rows=(), ttl=86400):
    if not analysis or analysis["kind"] in {"row_preview", "execution_plan"}:
        return None
    signature = hashlib.sha256(json.dumps([sql, parameters], sort_keys=True).encode()).hexdigest()
    revision = catalog_revision(session, source_id, epoch)
    values = [row[0][:128] for row in rows[:20] if row and isinstance(row[0], str)] if analysis["kind"] == "categorical_values" else []
    previous = session.scalar(QueryArtifactRepository._authorized(scope.workspace_id, scope.user_id, ttl).where(
        QueryArtifact.source_id == source_id, QueryArtifact.discovery.is_not(None),
        QueryArtifact.discovery["signature"].as_string() == signature).order_by(QueryArtifact.created_at.desc()).limit(1))
    change = {}
    if previous is not None:
        prior = json.loads(previous.result_json)
        change = {"prior_artifact_id": str(previous.id), "observation_changed": prior["rows"] != [list(row) for row in rows]
                  or prior["truncated"] != truncated}
    return {**analysis, **change, "signature": signature, "catalog_revision": str(revision) if revision else None,
            "search_values": values,
            "verification": "partial" if truncated else "observed_top_values" if analysis["kind"] in
            {"categorical_values", "pattern_discovery", "event_sequences"} else "verified_aggregate"}


def search_discoveries(session, scope, source_id, ttl, *, search="", table=None, column=None, schema_name=None,
                       kind=None, max_age=300, limit=5, include_stale=False):
    statement = QueryArtifactRepository._authorized(scope.workspace_id, scope.user_id, ttl).where(
        QueryArtifact.source_id == source_id, QueryArtifact.discovery.is_not(None))
    cutoff = utcnow() - timedelta(seconds=max_age)
    if not include_stale:
        statement = statement.where(QueryArtifact.created_at >= cutoff)
    document = QueryArtifact.discovery
    if table:
        statement = statement.where(func.lower(document["table"].as_string()) == table.lower())
    if column:
        statement = statement.where(func.lower(document["column"].as_string()) == column.lower())
    if schema_name:
        statement = statement.where(func.lower(document["schema"].as_string()) == schema_name.lower())
    if kind:
        statement = statement.where(document["kind"].as_string() == kind)
    if search:
        vector = func.to_tsvector("simple", func.concat_ws(" ", QueryArtifact.sql, document["search_values"].as_string()))
        query = func.plainto_tsquery("simple", search)
        statement = statement.where(vector.bool_op("@@")(query)).order_by(func.ts_rank_cd(vector, query).desc())
    results = []
    seen = set()
    revisions = {}
    for artifact in session.scalars(statement.order_by(QueryArtifact.created_at.desc(), QueryArtifact.id).limit(limit * 10)):
        metadata = artifact.discovery
        if artifact.grant_epoch not in revisions:
            revisions[artifact.grant_epoch] = catalog_revision(session, source_id, artifact.grant_epoch)
        revision = revisions[artifact.grant_epoch]
        fresh = artifact.created_at >= cutoff and metadata["catalog_revision"] == (str(revision) if revision else None)
        if (not fresh and not include_stale) or metadata["signature"] in seen:
            continue
        seen.add(metadata["signature"])
        result = json.loads(artifact.result_json)
        results.append({"artifact_id": str(artifact.id), "source_id": str(source_id), "grant_epoch": artifact.grant_epoch,
            "observed_at": artifact.created_at.isoformat(), "discovery": metadata, "freshness": "fresh" if fresh else "stale", "columns": result["columns"],
            "rows": result["rows"][:10], "row_count": result["row_count"], "truncated": result["truncated"],
            "preview_truncated": len(result["rows"]) > 10})
        if len(results) == limit:
            break
    return results
