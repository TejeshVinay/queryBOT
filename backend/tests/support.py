"""Shared test helpers: schema migrations and deterministic identity seeds."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.persistence.models import Membership, Source, SourceGrant, User, Workspace

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def apply_migrations(url: str) -> None:
    command.upgrade(alembic_config(url), "head")


@dataclass(frozen=True)
class Seed:
    workspace_a: uuid.UUID
    workspace_b: uuid.UUID
    workspace_c: uuid.UUID
    alice: uuid.UUID
    bob: uuid.UUID
    source_active: uuid.UUID
    source_inactive: uuid.UUID
    source_revoked: uuid.UUID
    source_ungranted: uuid.UUID
    source_beta: uuid.UUID


def fixture_token(subject: str, issuer: str = "fixture") -> str:
    return f"fixture:{issuer}:{subject}"


def seed_identity(session: Session) -> Seed:
    workspace_a = Workspace(name="Alpha")
    workspace_b = Workspace(name="Beta")
    workspace_c = Workspace(name="Gamma")
    alice = User(issuer="fixture", subject="alice", email="alice@example.test")
    bob = User(issuer="fixture", subject="bob")
    session.add_all([workspace_a, workspace_b, workspace_c, alice, bob])
    session.flush()

    session.add_all(
        [
            Membership(workspace_id=workspace_a.id, user_id=alice.id, role="owner"),
            Membership(workspace_id=workspace_b.id, user_id=alice.id, role="viewer"),
            Membership(workspace_id=workspace_a.id, user_id=bob.id, role="member"),
        ]
    )

    def make_source(workspace_id, alias, *, active=True, epoch=1) -> Source:
        return Source(
            workspace_id=workspace_id,
            kind="oracle",
            alias=alias,
            display_name=alias.replace("_", " ").title(),
            active=active,
            grant_epoch=epoch,
            connection_ref=alias,
            created_by=alice.id,
        )

    active = make_source(workspace_a.id, "ACTIVE_ALERT")
    inactive = make_source(workspace_a.id, "INACTIVE_ALERT", active=False)
    revoked = make_source(workspace_a.id, "REVOKED_ALERT", epoch=2)
    ungranted = make_source(workspace_a.id, "UNGRANTED_ALERT")
    beta = make_source(workspace_b.id, "BETA_ALERT")
    session.add_all([active, inactive, revoked, ungranted, beta])
    session.flush()

    session.add_all(
        [
            SourceGrant(
                source_id=active.id,
                workspace_id=workspace_a.id,
                subject_kind="workspace",
                grant_epoch=1,
            ),
            SourceGrant(
                source_id=inactive.id,
                workspace_id=workspace_a.id,
                subject_kind="workspace",
                grant_epoch=1,
            ),
            # Grant still says epoch 1 while the source advanced to 2: revocation by epoch bump.
            SourceGrant(
                source_id=revoked.id,
                workspace_id=workspace_a.id,
                subject_kind="workspace",
                grant_epoch=1,
            ),
            SourceGrant(
                source_id=beta.id,
                workspace_id=workspace_b.id,
                subject_kind="workspace",
                grant_epoch=1,
            ),
        ]
    )
    session.flush()

    return Seed(
        workspace_a=workspace_a.id,
        workspace_b=workspace_b.id,
        workspace_c=workspace_c.id,
        alice=alice.id,
        bob=bob.id,
        source_active=active.id,
        source_inactive=inactive.id,
        source_revoked=revoked.id,
        source_ungranted=ungranted.id,
        source_beta=beta.id,
    )
