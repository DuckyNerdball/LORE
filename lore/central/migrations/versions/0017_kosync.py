"""KOReader progress sync: kosync_accounts

One row per user: their sync server's address, user name, sign-in mode
(`standard` x-auth headers or `cwa` HTTP Basic auth), document-id method, and
the secret sealed with the master key (md5(password) in standard mode, the
password in cwa mode), with how the last sync went. Additive.

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kosync_accounts",
        sa.Column("user_id", sa.String(64),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("auth_mode", sa.String(16), nullable=False),
        sa.Column("hash_method", sa.String(16), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("nonce", sa.LargeBinary, nullable=False),
        sa.Column("key_version", sa.String(16), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("auth_mode IN ('standard', 'cwa')", name="ck_kosync_auth_mode"),
        sa.CheckConstraint("hash_method IN ('binary', 'filename')", name="ck_kosync_hash"),
    )


def downgrade() -> None:
    op.drop_table("kosync_accounts")
