"""Add password_reset_token table for secure password recovery."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4f8a2d9e1b6"
down_revision: Union[str, Sequence[str], None] = "b8e2f1a9c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "password_reset_token",
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(token_hash) = 64",
            name="ck_password_reset_token_hash_len",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.user_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("token_id"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_token_hash"),
    )
    op.create_index(
        "idx_password_reset_token_user_id",
        "password_reset_token",
        ["user_id"],
    )
    op.create_index(
        "idx_password_reset_token_expires_at",
        "password_reset_token",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_password_reset_token_expires_at",
        table_name="password_reset_token",
    )
    op.drop_index(
        "idx_password_reset_token_user_id",
        table_name="password_reset_token",
    )
    op.drop_table("password_reset_token")
