"""per-profile isolation: summaries keyed by field, runs indexed by profile

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-26
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

OLD_KEY = ["paper_id", "model", "prompt_version", "abstract_hash"]
NEW_KEY = ["paper_id", "field_id", "model", "prompt_version", "abstract_hash"]
NAMING = {"uq": "uq_%(table_name)s_key"}     # SQLite keeps the old constraint unnamed; this gives it a name that can be dropped


def _key_name(columns: list[str]) -> str:
    found = [c["name"] for c in sa.inspect(op.get_bind()).get_unique_constraints("paper_summaries") if c["column_names"] == columns]
    if not found:
        raise RuntimeError(f"paper_summaries has no unique constraint on {columns}")
    return found[0] or "uq_paper_summaries_key"


def upgrade() -> None:
    old = _key_name(OLD_KEY)
    with op.batch_alter_table("paper_summaries", schema=None, naming_convention=NAMING) as batch_op:
        batch_op.add_column(sa.Column("field_id", sa.String(length=64), server_default="", nullable=False))
        batch_op.drop_constraint(old, type_="unique")
        batch_op.create_unique_constraint("uq_paper_summaries_key", NEW_KEY)
    # everything cached so far was written for the only field there was
    op.execute("UPDATE paper_summaries SET field_id = 'migraine'")
    op.create_index("ix_runs_profile", "runs", ["profile_id"])


def downgrade() -> None:
    op.drop_index("ix_runs_profile", table_name="runs")
    new = _key_name(NEW_KEY)
    with op.batch_alter_table("paper_summaries", schema=None, naming_convention=NAMING) as batch_op:
        batch_op.drop_constraint(new, type_="unique")
        batch_op.create_unique_constraint("uq_paper_summaries_key", OLD_KEY)
        batch_op.drop_column("field_id")
