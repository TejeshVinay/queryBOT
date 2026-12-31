"""Explicit, private memory revisions, independent of model tool calls."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, select

from app.contracts.errors import AppError, ErrorCode
from app.persistence.models import Membership, MemoryFact


class MemoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scope: Literal["personal", "conversation"] = "personal"
    operation: Literal["remember", "update", "forget"]
    key: str = Field(min_length=1, max_length=120)
    value: str | None = Field(default=None, max_length=800)

    @field_validator("key", "value")
    @classmethod
    def valid_text(cls, value):
        if value is not None and (not value.strip() or "\x00" in value):
            raise ValueError("memory text cannot be empty or contain NUL")
        return value

    @model_validator(mode="after")
    def operation_value(self):
        if (self.operation == "forget") != (self.value is None):
            raise ValueError("remember/update require a value; forget does not accept one")
        return self


_TECH_BY_KIND = {
    "database": {"postgresql", "postgres", "mysql", "mariadb", "sqlite", "mongodb", "sql server", "oracle", "duckdb", "redis"},
    "language": {"python", "typescript", "javascript", "go", "golang", "rust", "java", "kotlin", "ruby", "c#", "c++", "php", "swift"},
    "framework": {"fastapi", "django", "flask", "express", "nestjs", "rails", "spring boot", ".net", "react"},
}
_PROJECT_NAME = r"[\w-]{1,20}(?: [\w-]{1,20}){0,3}"
_TECH_VALUE = r"[\w.+#-]+(?: [\w.+#-]+){0,3}"


def _technology_kind(value):
    return next((kind for kind, names in _TECH_BY_KIND.items() if value.casefold() in names), None)


def explicit_changes(message):
    """Recognize only complete, unambiguous write commands, never quoted examples."""
    command = message.strip().removesuffix(".")
    if "\x00" in command or len(command) > 1000:
        return []
    if match := re.fullmatch(rf"remember that (?:(?:my )?project )?({_PROJECT_NAME}) uses (.+)", command, re.I):
        project, stack = match.groups()
        entries = re.split(r",\s*(?:and\s+)?|\s+and\s+", stack, flags=re.I)
        if 1 <= len(entries) <= 5 and all(re.fullmatch(_TECH_VALUE, value) for value in entries):
            groups = {}
            for value in entries:
                groups.setdefault(_technology_kind(value) or "stack", []).append(value)
            return [MemoryChange(operation="remember", key=f"project {project} {kind}", value=", ".join(values))
                    for kind, values in groups.items()]
    if match := re.fullmatch(rf"(?:we have |we )?migrated (?:project )?({_PROJECT_NAME}) from ({_TECH_VALUE}) to ({_TECH_VALUE})[.!]\s*update your memory", command, re.I):
        project, old, new = match.groups()
        kind = _technology_kind(old)
        if kind and kind == _technology_kind(new):
            return [MemoryChange(operation="update", key=f"project {project} {kind}", value=new)]
    if match := re.fullmatch(rf"(?:update|remember) (?:that )?(?:project )?({_PROJECT_NAME}) now uses ({_TECH_VALUE})", command, re.I):
        project, value = match.groups()
        kind = _technology_kind(value) or "stack"
        return [MemoryChange(operation="update" if command.lower().startswith("update") else "remember",
                             key=f"project {project} {kind}", value=value)]
    if match := re.fullmatch(r"remember that my preferred ([\w -]{1,90}) is ([\w .+#/-]{1,120})", command, re.I):
        return [MemoryChange(operation="remember", key=f"{match[1]} preference", value=match[2])]
    if match := re.fullmatch(r"remember that I prefer ([\w .+#/-]{1,120})", command, re.I):
        return [MemoryChange(operation="remember", key="preferred language", value=match[1])]
    if match := re.fullmatch(r"(remember|update) (?:my )?([^:=\n]{1,120})\s*[:=]\s*([^\n]{1,800})", command, re.I):
        if match[2].strip() and match[3].strip() and "\x00" not in command:
            return [MemoryChange(operation=match[1].lower(), key=match[2], value=match[3])]
    if match := re.fullmatch(rf"forget (?:my )?(?:saved )?project ({_PROJECT_NAME}) (database|language|framework|stack)", command, re.I):
        return [MemoryChange(operation="forget", key=f"project {match[1]} {match[2]}")]
    if match := re.fullmatch(r"forget my ([\w -]{1,120})", command, re.I):
        if match[1].strip():
            return [MemoryChange(operation="forget", key=match[1])]
    return []


def facts(session, scope, bucket):
    return select(MemoryFact).join(Membership, (Membership.workspace_id == MemoryFact.workspace_id)
        & (Membership.user_id == MemoryFact.user_id)).where(MemoryFact.workspace_id == scope.workspace_id,
        MemoryFact.user_id == scope.user_id, MemoryFact.bucket == bucket)


def apply_change(session, scope, bucket, change, source_message_id=None, *, expected_revision=None):
    # Serialize revisions even when a key has no active version yet.
    member = session.scalar(select(Membership).where(Membership.workspace_id == scope.workspace_id,
        Membership.user_id == scope.user_id).with_for_update(key_share=True).execution_options(populate_existing=True))
    if member is None:
        raise AppError(ErrorCode.NOT_FOUND, "memory scope not found")
    if expected_revision is not None and member.memory_revision != expected_revision:
        raise AppError(ErrorCode.CONFLICT, "saved memory changed after this turn started; send the command again")
    if change.operation != "forget" and not member.memory_settings.get("persistent_writes", True):
        raise AppError(ErrorCode.CONFLICT, "persistent memory writes are disabled")
    key = " ".join(change.key.lower().split())
    if change.operation == "forget":
        member.memory_revision += 1
        deleted = session.execute(delete(MemoryFact).where(MemoryFact.workspace_id == scope.workspace_id,
            MemoryFact.user_id == scope.user_id, MemoryFact.bucket == bucket, MemoryFact.key == key).returning(MemoryFact.id)).first()
        return bool(deleted)
    old = session.scalar(facts(session, scope, bucket).where(MemoryFact.active.is_(True), MemoryFact.key == key))
    if old is None and change.operation == "update":
        raise AppError(ErrorCode.NOT_FOUND, "active memory not found")
    if old is not None:
        if old.value == change.value:
            return old
        old.active = False
        session.flush()
    fact = MemoryFact(workspace_id=scope.workspace_id, user_id=scope.user_id, bucket=bucket,
        key=key, value=change.value, active=True, source_message_id=source_message_id,
        supersedes_id=old.id if old else None)
    session.add(fact)
    member.memory_revision += 1
    session.flush()
    return fact


def fact_payload(fact):
    return {name: getattr(fact, name) for name in ("id", "key", "value", "active", "source_message_id",
                                                  "supersedes_id", "created_at")}


def relevant_facts(session, scope, bucket, query, *, original=False):
    terms = set(re.findall(r"\w{3,}", query.lower())) - {"the", "which", "about", "what", "using", "have", "with"}
    if not terms:
        return []
    statement = facts(session, scope, bucket)
    if not original:
        statement = statement.where(MemoryFact.active.is_(True))
    rows = list(session.scalars(statement.order_by(MemoryFact.created_at.asc() if original else MemoryFact.created_at.desc(),
                                                    MemoryFact.id).limit(100)))
    project_rows = [row for row in rows if row.key.startswith("project ") and
                    re.search(r"(?<!\w)" + re.escape(row.key[8:].rsplit(" ", 1)[0]) + r"(?!\w)", query, re.I)]
    implicit_project = not original and re.search(r"\bmy project\b", query, re.I) and not project_rows
    if implicit_project:
        known = {row.key[8:].rsplit(" ", 1)[0] for row in rows if row.key.startswith("project ")}
        if len(known) == 1 and len(rows) < 100:
            project_rows = [row for row in rows if row.key.startswith("project ")]
    if project_rows:
        kinds = terms & {"database", "language", "framework"}
        return [row for row in project_rows if implicit_project or not kinds or row.key.rsplit(" ", 1)[-1] in kinds][:4]
    if original:
        return []
    return [row for row in rows if not row.key.startswith("project ") and terms.intersection(re.findall(r"\w{3,}", row.key))][:4]
