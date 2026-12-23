"""Reader-first: whether new books are processed automatically

`users.auto_process`: the reader's choice; NULL until they have made one
(uploads then stay readable, unprocessed). Accounts that already had a
provider key when this shipped keep today's behaviour: ON. On a self-hosted
server with a provider for everyone, that is every existing account.

Revision ID: 0018
Revises: 0017
"""
import os

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("auto_process", sa.Boolean, nullable=True))
    users = sa.table("users", sa.column("id", sa.String), sa.column("auto_process", sa.Boolean))
    keys = sa.table("api_keys", sa.column("user_id", sa.String))
    settings = sa.table("server_settings", sa.column("key", sa.String))
    bind = op.get_bind()
    # The provider for everyone (the admin's, or a local model from the environment).
    everyone = bool(os.environ.get("LORE_LLM_BASE_URL", "").strip()) or bind.execute(
        sa.select(settings.c.key).where(settings.c.key == "provider")).first() is not None
    update = users.update().values(auto_process=True)
    if not everyone:
        update = update.where(users.c.id.in_(sa.select(keys.c.user_id)))
    bind.execute(update)


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        # Not batch mode: rebuilding `users` would cascade-delete (see 0010).
        op.execute("ALTER TABLE users DROP COLUMN auto_process")
    else:
        op.drop_column("users", "auto_process")
