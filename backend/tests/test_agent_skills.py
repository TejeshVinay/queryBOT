import pytest

from app.agent.skills import SkillRegistry


def test_bundled_skill_discovery_and_reference_loading():
    registry = SkillRegistry()
    metadata = next(item for item in registry.list() if item["name"] == "sql-analysis")
    assert set(metadata) == {"name", "description"}
    skill = registry.load("sql-analysis")
    assert "Bind user-provided scalar" in skill["instructions"]
    assert skill["resources"] == ["checks.md"]
    assert "half-open" in registry.resource("sql-analysis", "checks.md")["content"]
    with pytest.raises(ValueError):
        registry.resource("sql-analysis", "../SKILL.md")


def test_all_core_analytical_skills_are_available():
    registry = SkillRegistry()
    names = {item["name"] for item in registry.list()}
    required = {"database-exploration", "data-profiling", "sql-formulation", "inter-table-analysis",
        "statistical-analysis", "comparative-analysis", "temporal-analysis", "diagnostic-analysis",
        "pattern-discovery", "text-analysis", "analytical-validation", "rule-formulation", "analytical-reporting"}
    assert required <= names
    assert all(registry.load(name)["instructions"] for name in required)
