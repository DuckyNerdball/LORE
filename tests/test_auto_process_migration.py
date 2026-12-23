"""Migration 0018: whoever had a provider key when reader-first shipped keeps
having added books processed; everyone else has not chosen yet."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from lore.central import db as central
from lore.central import prefs


def _database(tmp_path, *, server_provider: bool):
    url = f"sqlite:///{tmp_path / 'central.db'}"
    central.upgrade(url, "0017")
    engine = central.make_engine(url)
    with engine.begin() as conn:
        for user in ("keyed", "keyless"):
            conn.execute(sa.text(
                "INSERT INTO users (id, email, role, status, created_at)"
                " VALUES (:id, :email, 'user', 'active', '2026-12-01')"),
                {"id": user, "email": f"{user}@example.org"})
        conn.execute(sa.text(
            "INSERT INTO api_keys (user_id, provider, ciphertext, nonce, key_version,"
            " last4, added_at) VALUES ('keyed', 'gemini', x'00', x'00', 'v1', 'abcd',"
            " '2026-12-01')"))
        if server_provider:
            conn.execute(sa.text(
                "INSERT INTO server_settings (key, value, updated_at)"
                " VALUES ('provider', '{}', '2026-12-01')"))
    central.upgrade(url)
    return central.make_session_factory(engine)


@pytest.mark.parametrize("server_provider, keyless", [(False, None), (True, True)])
def test_accounts_with_a_key_keep_processing_on(tmp_path, monkeypatch,
                                                server_provider, keyless):
    monkeypatch.delenv("LORE_LLM_BASE_URL", raising=False)
    sessions = _database(tmp_path, server_provider=server_provider)
    with sessions() as session:
        assert prefs.auto_process(session, "keyed") is True
        assert prefs.auto_process(session, "keyless") is keyless
