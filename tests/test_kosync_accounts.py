"""Where sync settings live: sealed in the central database, a 600 file locally."""
import os
import stat
from datetime import datetime, timezone

from lore.central.keys import MasterKeys, rotate_all
from lore.central.models import KosyncAccount
from lore.kosync.accounts import CentralAccounts, LocalAccounts
from lore.kosync.client import CWA, STANDARD, Account, auth_key
from tests.central_fixtures import central_sessions

NOW = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)
OLD, NEW = MasterKeys(bytes(range(32))), MasterKeys(bytes(range(1, 33)), bytes(range(32)))


def test_central_settings_are_sealed_per_user(tmp_path):
    sessions, _ = central_sessions(tmp_path)
    store = CentralAccounts(sessions, OLD)
    store.save("alice", Account("https://s.example", "ann", CWA, secret="hunter2"))
    store.save("bob", Account("https://s.example", "bob", STANDARD, secret=auth_key("x")))
    assert store.get("alice").account.secret == "hunter2"
    assert store.get("bob").account.secret == auth_key("x")
    with sessions() as db:
        row = db.get(KosyncAccount, "alice")
        assert b"hunter2" not in row.ciphertext
        # A row copied to another user does not open for them.
        bob = db.get(KosyncAccount, "bob")
        bob.ciphertext, bob.nonce = row.ciphertext, row.nonce
        db.commit()
    assert store.get("bob").account.secret == ""
    store.record("alice", NOW, None)
    store.record("alice", NOW, "Couldn't reach the sync server.")
    got = store.get("alice")
    assert got.last_sync_at == NOW and got.last_error.startswith("Couldn't")
    assert sorted(store.users()) == ["alice", "bob"]
    assert store.delete("alice") and store.get("alice") is None


def test_rotating_the_master_key_reseals_sync_secrets(tmp_path):
    sessions, _ = central_sessions(tmp_path)
    CentralAccounts(sessions, OLD).save("alice", Account("https://s", "ann", CWA, secret="pw"))
    assert rotate_all(sessions, NEW) == 1
    with sessions() as db:
        assert db.get(KosyncAccount, "alice").key_version == NEW.version
    assert CentralAccounts(sessions, MasterKeys(NEW.current)).get("alice").account.secret == "pw"


def test_local_settings_are_a_private_file(tmp_path):
    store = LocalAccounts(tmp_path)
    assert store.get("local") is None and store.users() == []
    store.save("local", Account("http://192.168.1.2:7200", "ann", STANDARD, secret=auth_key("pw")))
    path = tmp_path / "kosync.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    store.record("local", NOW, None)
    got = store.get("local")
    assert got.account.secret == auth_key("pw") and got.last_sync_at == NOW
    assert store.users() == ["local"]
    assert store.delete("local") and not path.exists()
