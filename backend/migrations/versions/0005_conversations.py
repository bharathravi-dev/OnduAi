"""conversations and meetings, and what a draft is for"""

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels = None
depends_on = None

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"
KINDS = "MESSAGE_SENT REPLY_RECEIVED MEETING_BOOKED MEETING_HELD MEETING_CANCELLED WON LOST REOPENED".split()
STAGES = "CONTACTED IN_CONVERSATION MEETING_BOOKED MEETING_HELD WON LOST".split()
PURPOSES = "FIRST_MESSAGE FOLLOW_UP MEETING_REQUEST".split()


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _entity(*more: sa.schema.SchemaItem) -> list[sa.schema.SchemaItem]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        *more,
    ]


def _ref(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["organisation_id", column],
        [f"{target}.organisation_id", f"{target}.id"],
        name=op.f(f"fk_{table}_organisation_id_{column}"),
    )


def _common(table: str) -> list[sa.schema.SchemaItem]:
    return [
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"], name=op.f(f"fk_{table}_organisation_id")),
        sa.UniqueConstraint("organisation_id", "id", name=op.f(f"uq_{table}_organisation_id_id")),
    ]


def upgrade() -> None:
    op.add_column("outreach_drafts", sa.Column("purpose", sa.String(), server_default="FIRST_MESSAGE", nullable=False))
    op.create_check_constraint("purpose", "outreach_drafts", _in("purpose", PURPOSES))
    op.create_table(
        "conversations",
        *_entity(
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("opportunity_id", sa.Uuid(), nullable=False),
            sa.Column("stage", sa.String(), nullable=False),
            sa.Column("meeting_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("next_step", sa.String(), nullable=True),
        ),
        *_common("conversations"),
        _ref("conversations", "opportunity_id", "opportunities"),
        sa.UniqueConstraint("opportunity_id", name=op.f("uq_conversations_opportunity_id")),
        sa.CheckConstraint(_in("stage", STAGES), name="stage"),
        sa.CheckConstraint("stage <> 'MEETING_BOOKED' OR meeting_at IS NOT NULL", name="meeting"),
    )
    op.create_index(op.f("ix_conversations_organisation_id_stage"), "conversations", ["organisation_id", "stage"])
    op.create_table(
        "conversation_events",
        *_entity(
            sa.Column("conversation_id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("draft_id", sa.Uuid(), nullable=True),
            sa.Column("meeting_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("note", sa.String(), nullable=True),
        ),
        *_common("conversation_events"),
        _ref("conversation_events", "conversation_id", "conversations"),
        _ref("conversation_events", "user_id", "users"),
        _ref("conversation_events", "draft_id", "outreach_drafts"),
        sa.UniqueConstraint("draft_id", name=op.f("uq_conversation_events_draft_id")),
        sa.CheckConstraint(_in("kind", KINDS), name="kind"),
    )
    op.create_index(op.f("ix_conversation_events_conversation_id"), "conversation_events", ["conversation_id"])
    for table, rights in (("conversations", "SELECT, INSERT, UPDATE"), ("conversation_events", "SELECT, INSERT")):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_isolation ON {table} "
            f"USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG})"
        )
        op.execute(f"GRANT {rights} ON {table} TO onduai_app")


def downgrade() -> None:
    op.drop_table("conversation_events")
    op.drop_table("conversations")
    op.drop_constraint(op.f("ck_outreach_drafts_purpose"), "outreach_drafts")
    op.drop_column("outreach_drafts", "purpose")
