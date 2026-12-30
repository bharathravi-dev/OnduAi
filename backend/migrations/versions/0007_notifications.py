"""notices for the people who use the app"""

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels = None
depends_on = None

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("target_type", sa.String(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"], name=op.f("fk_notifications_organisation_id")),
        sa.ForeignKeyConstraint(
            ["organisation_id", "user_id"],
            ["users.organisation_id", "users.id"],
            name=op.f("fk_notifications_organisation_id_user_id"),
        ),
        sa.UniqueConstraint("organisation_id", "id", name=op.f("uq_notifications_organisation_id_id")),
        sa.UniqueConstraint(
            "organisation_id", "user_id", "event_key", name=op.f("uq_notifications_organisation_id_user_id_event_key")
        ),
        sa.CheckConstraint(
            "kind IN ('RUN_FINISHED', 'WATCH_EVENT', 'APPROVAL_NEEDED', 'APPROVAL_DECIDED')", name="kind"
        ),
        sa.CheckConstraint("target_type IN ('execution', 'company', 'outreach_draft')", name="target_type"),
    )
    op.create_index(op.f("ix_notifications_user_id_created_at"), "notifications", ["user_id", "created_at"])
    op.execute("ALTER TABLE notifications ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE notifications FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY notifications_isolation ON notifications "
        f"USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE (read_at) ON notifications TO onduai_app")


def downgrade() -> None:
    op.drop_table("notifications")
