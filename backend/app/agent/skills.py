"""Progressive loading of bundled analytical skills.

The SKILL.md frontmatter loader and directory registry are adapted from
DB-GPT's FileBasedSkill and SkillRegistry. See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_RESOURCE = re.compile(r"[a-z0-9][a-z0-9_-]*\.md")
BUNDLED_SKILLS = Path(__file__).resolve().parents[3] / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    file: Path


class SkillRegistry:
    def __init__(self, root: Path = BUNDLED_SKILLS):
        self._skills: dict[str, Skill] = {}
        for file in sorted(root.glob("*/SKILL.md")):
            if file.is_symlink() or file.parent.is_symlink():
                continue
            with file.open(encoding="utf-8") as stream:
                if stream.readline(5).strip() != "---":
                    raise ValueError("invalid skill frontmatter")
                lines = []
                for line in iter(lambda: stream.readline(1024), ""):
                    if line.strip() == "---":
                        break
                    lines.append(line)
                    if len(lines) > 24:
                        raise ValueError("skill frontmatter exceeds limit")
                else:
                    raise ValueError("unterminated skill frontmatter")
            metadata = yaml.safe_load("".join(lines))
            if not isinstance(metadata, dict):
                raise ValueError("invalid skill metadata")
            name, description = metadata.get("name"), metadata.get("description")
            if (not isinstance(name, str) or not _SLUG.fullmatch(name) or name != file.parent.name
                    or not isinstance(description, str) or not 1 <= len(description) <= 250):
                raise ValueError("invalid skill metadata")
            self._skills[name] = Skill(name, description, file)

    def list(self) -> list[dict[str, str]]:
        return [{"name": skill.name, "description": skill.description} for skill in self._skills.values()]

    def for_question(self, question: str) -> dict[str, str]:
        """Load a small starting set. The agent can add skills after discovery."""
        selected = ["sql-formulation", "analytical-validation", "analytical-reporting"]
        triggers = {
            "inter-table-analysis": r"join|relationship|across|\bby\b|each|per\b|categor|vendor|territor|component",
            "temporal-analysis": r"\b20\d\d\b|date|year|month|quarter|histor|period|cohort|trend|late",
            "comparative-analysis": r"compar|versus|change|growth|rate|percent|rank|top\b|cohort",
            "pattern-discovery": r"pattern|recurr|frequen|repeat",
            "rule-formulation": r"grouping rule|workbook|membership",
            "data-profiling": r"missing|null|duplicate|profil|distribution",
            "text-analysis": r"text|normaliz|spelling|fuzzy",
            "diagnostic-analysis": r"anomal|why\b|diagnos|root cause",
            "statistical-analysis": r"correlat|statistic|variance|deviation",
        }
        selected.extend(name for name, pattern in triggers.items() if re.search(pattern, question, re.I))
        return {name: self.load(name)["instructions"] for name in selected if name in self._skills}

    def load(self, name: str) -> dict:
        skill = self._skills.get(name)
        if skill is None:
            raise ValueError("skill not found")
        content = self._read(skill.file, 12_288)
        instructions = content.split("\n---\n", 1)[1].strip()
        references = skill.file.parent / "references"
        resources = [path.name for path in sorted(references.glob("*.md"))
                     if not references.is_symlink() and not path.is_symlink()
                     and path.is_file() and _RESOURCE.fullmatch(path.name)]
        return {"name": name, "instructions": instructions, "resources": resources}

    def resource(self, name: str, filename: str) -> dict:
        skill = self._skills.get(name)
        if skill is None or not _RESOURCE.fullmatch(filename):
            raise ValueError("skill resource not found")
        references = skill.file.parent / "references"
        path = references / filename
        if references.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError("skill resource not found")
        return {"skill": name, "resource": filename, "content": self._read(path, 4096)}

    @staticmethod
    def _read(path: Path, byte_limit: int) -> str:
        with path.open("rb") as stream:
            raw = stream.read(byte_limit + 1)
        if len(raw) > byte_limit:
            raise ValueError("skill content exceeds limit")
        return raw.decode("utf-8").replace("\r\n", "\n")
