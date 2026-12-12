"""`lore diagnose`: why a question finds no passages, and the compose file
forwarding every setting the self-hosting guide tells people to set."""
import re
from pathlib import Path

import pytest

from lore.config import LoreConfig
from lore.db.lance_store import LanceStore
from lore.db.sqlite import open_db
from lore.diagnose import NoLibrary, diagnose, resolve_library, safe_url
from lore.reading_position import ReadingPosition, set_position
from tests.position_fixtures import HOLLOW, build_position_library
from tests.worlds_fixtures import unit

ROOT = Path(__file__).resolve().parents[1]


def run(config, vector, question="who is vin") -> str:
    lines: list[str] = []

    async def embed(texts):
        return [vector for _ in texts]

    diagnose(config, question, embed=embed, out=lines.append)
    return "\n".join(lines)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("LORE_SELFHOST", "LORE_MULTI_USER", "LORE_LLM_API_KEY", "LORE_EMBED_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_no_chunks(tmp_path):
    config = LoreConfig(data_dir=tmp_path / "data")
    open_db(config.sqlite_path).close()
    LanceStore(config.lancedb_dir)
    report = run(config, unit(0))
    assert "NO CHUNKS" in report


def test_all_below_the_floor(tmp_path):
    config = build_position_library(tmp_path, one_world=True)
    report = run(config, unit(300))  # nothing like any chunk
    assert "ALL BELOW THE FLOOR" in report
    assert "RELEVANCE_FLOOR = 0.62" in report
    assert "dimension 768, norm 1.0000" in report


def test_ok_when_the_question_is_near(tmp_path):
    config = build_position_library(tmp_path, one_world=True)
    report = run(config, unit(0))
    assert "verdict: OK" in report
    assert "'Hollow Gate'" in report


def test_removed_by_the_reading_position(tmp_path):
    config = build_position_library(tmp_path, one_world=True)
    conn = open_db(config.sqlite_path)
    wid = conn.execute("SELECT id FROM worlds WHERE name = ?", (HOLLOW,)).fetchone()[0]
    set_position(conn, ReadingPosition(wid, "hb1", 0, (), True))  # before chapter 1
    conn.close()
    report = run(config, unit(0))
    assert "REMOVED BY THE READING POSITION" in report
    assert "ON -- Hollow Gate" in report
    assert "without the reading position" in report


def test_no_secret_is_printed(tmp_path, monkeypatch):
    config = build_position_library(tmp_path, one_world=True)
    monkeypatch.setenv("LORE_LLM_API_KEY", "sk-AAA111")
    monkeypatch.setenv("LORE_EMBED_API_KEY", "sk-BBB222")
    monkeypatch.setenv("LORE_EMBED_BASE_URL", "http://user:hunter2@10.0.0.1:8081/v1")
    config = LoreConfig.load(None).model_copy(update={"data_dir": config.data_dir})
    report = run(config, unit(0))
    assert not any(t in report for t in ("AAA111", "BBB222", "hunter2"))
    assert "LORE_LLM_API_KEY" in report  # named as set, never its value


def test_safe_url_strips_credentials():
    assert safe_url("http://u:p@host:81/v1") == "http://host:81/v1"
    assert safe_url("") == "(none)"


def test_user_resolution_in_the_self_host_layout(tmp_path, monkeypatch):
    from lore.central.db import database_url, make_engine, make_session_factory, upgrade
    from lore.central.models import User
    monkeypatch.setenv("LORE_SELFHOST", "1")
    base = LoreConfig(data_dir=tmp_path / "data")
    base.data_dir.mkdir()
    url = database_url(base)
    upgrade(url)
    engine = make_engine(url)
    with make_session_factory(engine)() as db:
        db.add_all([User(id="u-admin", email="Admin@x.org", role="admin"),
                    User(id="u-two", email="two@x.org", role="user")])
        db.commit()
    engine.dispose()
    lines: list[str] = []
    assert resolve_library(base, None, lines.append).data_dir == base.data_dir / "users" / "u-admin"
    assert resolve_library(base, "TWO@x.org", lines.append).data_dir.name == "u-two"
    with pytest.raises(NoLibrary):
        resolve_library(base, "nobody@x.org", lines.append)
    assert not any("password" in line.lower() for line in lines)


# --- the compose file forwards what the self-hosting guide says to set --------------

def _documented_variables() -> set[str]:
    text = (ROOT / "docs" / "self-hosting.md").read_text()
    table = text.split("## Settings", 1)[1].split("\n### ", 1)[0]
    found = set()
    for line in table.splitlines():
        if line.startswith("|"):
            first_cell = line.split("|")[1]
            found |= set(re.findall(r"`(LORE_[A-Z_]+)`", first_cell))
    return found


def test_compose_forwards_every_documented_setting():
    text = (ROOT / "docker-compose.yml").read_text()
    block = text.split("x-lore-env:", 1)[1].split("\nx-lore:", 1)[0]
    # `  LORE_X: ${LORE_X:-}`: forwarded from the shell/.env, not just set here.
    forwarded = set(re.findall(r"^  (LORE_[A-Z_]+): \$\{\1[:-]", block, re.M))
    documented = _documented_variables()
    assert {"LORE_EMBED_BASE_URL", "LORE_LLM_MODEL"} <= documented  # the parse found the table
    # Read by compose itself (ports, the image), not by the containers.
    compose_only = {"LORE_PORT", "LORE_BIND", "LORE_VERSION"}
    missing = documented - compose_only - forwarded
    assert not missing, f"documented in the Settings table but not forwarded: {sorted(missing)}"


def test_forwarded_settings_are_empty_safe(monkeypatch):
    """An empty variable (compose's `${VAR:-}`) behaves as unset."""
    for name in ("LORE_EMBED_BASE_URL", "LORE_EMBED_MODEL", "LORE_LLM_BASE_URL",
                 "LORE_LLM_MODEL", "LORE_OLLAMA_HOST", "LORE_DATA_DIR"):
        monkeypatch.setenv(name, "")
    cfg = LoreConfig.load(Path("does-not-exist.toml"))
    assert cfg.ollama.embed_base_url == ""
    assert cfg.extraction.embed_model_ollama == LoreConfig().extraction.embed_model_ollama
    assert cfg.ollama.host == LoreConfig().ollama.host
    from lore.central.keys import _env_server_value
    assert _env_server_value() is None
