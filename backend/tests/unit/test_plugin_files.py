"""Plugin folders are read as data. Nothing in them may run, hide or widen what an agent can do."""

import json
import shutil
from pathlib import Path

import pytest

from app.agents.registry import _PROMPTS as PROMPTS
from app.agents.registry import all_agents
from app.plugins.manifest import PLUGIN_TOOLS, discover, find, read
from app.plugins.packs import MAX_TEXT, PackError, load_pack
from app.plugins.service import run_checks

PLUGINS = Path(__file__).parents[3] / "plugins"


@pytest.fixture
def copy(tmp_path):
    def make(name):
        shutil.copytree(PLUGINS / name, tmp_path / name)
        return tmp_path / name

    return make


def test_every_plugin_in_the_repository_is_valid():
    found = discover(str(PLUGINS))
    assert set(found) == {
        "bmad-agents",
        "local-search",
        "sample-events",
        "claude",
        "gemini",
        "huggingface",
        "ollama",
        "openai",
    }
    assert {name: p.problem for name, p in found.items() if p.problem} == {}


def test_the_pack_has_all_agents_with_the_specified_rules_and_tools():
    skills = load_pack(read(PLUGINS / "bmad-agents"))
    assert set(skills) == set(all_agents())
    for code, skill in skills.items():
        assert skill.references == {"rules.md": (PROMPTS / f"{code}.txt").read_text(encoding="utf-8")}
        assert "On activation" in skill.instructions


def test_adk_can_open_every_skill_but_has_nothing_to_run():
    import asyncio

    from app.agents.runtime import _skill_toolset

    for skill in load_pack(read(PLUGINS / "bmad-agents")).values():
        tools = asyncio.run(_skill_toolset(skill).get_tools())
        assert {tool.name for tool in tools} == {"load_skill", "load_skill_resource"}


@pytest.mark.parametrize(
    ("place", "change", "reason"),
    [
        ("scripts/run.py", lambda _: "print(1)", "not allowed"),
        ("references/run.sh", lambda _: "ls", "not allowed"),
        ("SKILL.md", lambda s: s.replace("fetch_webpage", "fetch_webpage web_search"), "may never use web_search"),
        ("SKILL.md", lambda s: s.replace("  agent:", "  adk_additional_tools: x\n  agent:"), "metadata"),
        ("SKILL.md", lambda s: s.replace("metadata:", "hooks: x\nmetadata:"), "fields not allowed: hooks"),
        ("SKILL.md", lambda s: s.replace("name: onduai-fact-checker", "name: other"), "folder's name"),
        ("SKILL.md", lambda s: "no front matter", "front matter"),
        ("SKILL.md", lambda s: s + "x" * MAX_TEXT, "too long"),
    ],
)
def test_an_unsafe_skill_is_refused(copy, place, change, reason):
    pack = copy("bmad-agents")
    file = pack / "onduai-fact-checker" / place
    file.parent.mkdir(exist_ok=True)
    file.write_text(change(file.read_text() if file.exists() else ""))
    with pytest.raises(PackError, match=reason):
        load_pack(read(pack))
    assert not all(c.passed for c in run_checks(read(pack)))


def test_a_pack_without_a_core_agent_does_not_pass(copy):
    pack = copy("bmad-agents")
    manifest = json.loads((pack / "plugin.json").read_text())
    del manifest["agents"]["AG-011"]
    (pack / "plugin.json").write_text(json.dumps(manifest))
    assert [c.detail for c in run_checks(read(pack)) if not c.passed] == ["Missing: AG-011"]


@pytest.mark.parametrize(
    "change",
    [
        {"tools": ["calculate_opportunity_score"]},
        {"tools": ["search_companies"]},
        {"name": "another"},
        {"kind": "MODEL"},
        {"version": "1"},
        {"script": "run.py"},
        {"server": {"url": "http://example.com/mcp", "domains": ["a.com"], "modes": ["LIVE"]}},
        {"server": {"url": "https://me:pw@example.com/mcp", "domains": ["a.com"], "modes": ["LIVE"]}},
        {"server": {"url": "https://a.com/mcp", "domains": ["a.com"], "modes": ["LIVE"], "tokenEnv": "DATABASE_URL"}},
        {"server": {"url": "https://a.com/mcp", "domains": [], "modes": ["LIVE"]}},
    ],
)
def test_a_bad_manifest_is_refused(copy, change):
    plugin = copy("sample-events")
    manifest = json.loads((plugin / "plugin.json").read_text()) | change
    (plugin / "plugin.json").write_text(json.dumps(manifest))
    assert read(plugin).manifest is None
    assert read(plugin).problem


def test_no_plugin_can_replace_scoring_verification_or_identity():
    assert not PLUGIN_TOOLS & {
        "calculate_opportunity_score",
        "verify_source",
        "search_companies",
        "get_company_profile",
    }


def test_any_change_gives_a_new_digest_and_links_are_refused(copy):
    pack = copy("bmad-agents")
    before = read(pack).digest
    skill = pack / "onduai-fact-checker" / "SKILL.md"
    skill.write_text(skill.read_text() + "\nOne more line.\n")
    assert read(pack).digest != before
    (pack / "link.md").symlink_to("/etc/hostname")
    assert "links" in read(pack).problem


def test_a_name_cannot_leave_the_plugin_folder(tmp_path):
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugin.json").write_text("{}")
    for name in ("..", "../plugins", ".", "/etc", ""):
        assert find(str(tmp_path / "plugins"), name) is None
