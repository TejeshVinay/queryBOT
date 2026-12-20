"""Report or remove one bounded batch of expired QueryBOT query results."""
from __future__ import annotations

import argparse
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db import get_engine, transaction
from app.managed_datasets import cleanup_orphans
from app.persistence.models import InvestigationRun, QueryArtifact
from app.persistence.repositories import utcnow
from app.settings import Settings


def cleanup(settings, *, apply: bool, limit: int) -> int:
    if not 1 <= limit <= 10000:
        raise ValueError("limit must be between 1 and 10000")
    cutoff = utcnow() - timedelta(seconds=settings.result_ttl_seconds)
    with Session(get_engine(settings)) as session, transaction(session):
        eligible = select(QueryArtifact.id).where(QueryArtifact.created_at <= cutoff)
        if not apply:
            return int(session.scalar(select(func.count()).select_from(eligible.subquery())))
        batch = eligible.order_by(QueryArtifact.created_at, QueryArtifact.id).limit(limit).with_for_update(skip_locked=True)
        return session.execute(delete(QueryArtifact).where(QueryArtifact.id.in_(batch))).rowcount


def cleanup_investigation_objectives(settings, *, apply: bool, limit: int) -> int:
    if not 1 <= limit <= 10000:
        raise ValueError("limit must be between 1 and 10000")
    now = utcnow()
    cutoff = now - timedelta(seconds=settings.result_ttl_seconds)
    with Session(get_engine(settings)) as session, transaction(session):
        eligible = select(InvestigationRun.id).where(InvestigationRun.started_at <= cutoff,
            InvestigationRun.deadline <= now, InvestigationRun.request_payload.is_not(None))
        if not apply:
            return int(session.scalar(select(func.count()).select_from(eligible.subquery())))
        batch = eligible.order_by(InvestigationRun.started_at, InvestigationRun.id).limit(limit).with_for_update(skip_locked=True)
        return session.execute(update(InvestigationRun).where(InvestigationRun.id.in_(batch))
                               .values(request_payload=None, checkpoint=None)).rowcount


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    settings = Settings()
    count = cleanup(settings, apply=args.apply, limit=args.limit)
    print(f"{'Removed' if args.apply else 'Eligible'} expired results: {count}")
    count = cleanup_investigation_objectives(settings, apply=args.apply, limit=args.limit)
    print(f"{'Removed' if args.apply else 'Eligible'} expired investigation objectives: {count}")
    if settings.is_local:
        count = cleanup_orphans(settings, apply=args.apply, limit=args.limit)
        print(f"{'Removed' if args.apply else 'Eligible'} abandoned managed dataset files: {count}")
