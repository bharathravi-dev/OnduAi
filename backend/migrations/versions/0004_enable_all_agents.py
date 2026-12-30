"""all fifteen agents can run now"""

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels = None
depends_on = None

LATER = "('AG-003','AG-007','AG-010','AG-012','AG-013','AG-014','AG-015')"


def _set(enabled: str) -> None:
    # The owner is held to one organisation too, so the rule is lifted inside this transaction only.
    op.execute("ALTER TABLE agent_registry NO FORCE ROW LEVEL SECURITY")
    op.execute(f"UPDATE agent_registry SET enabled = {enabled} WHERE agent_code IN {LATER}")  # noqa: S608
    op.execute("ALTER TABLE agent_registry FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
