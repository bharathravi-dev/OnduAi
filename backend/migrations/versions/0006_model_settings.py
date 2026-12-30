"""the model an organisation chose, and its locked API keys"""

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels = None
depends_on = None

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"
PROVIDERS = "fixture ollama local-server huggingface claude gemini openai".split()


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _entity(*more: sa.schema.SchemaItem) -> list[sa.schema.SchemaItem]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        *more,
    ]


def _common(table: str) -> list[sa.schema.SchemaItem]:
    return [
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"], name=op.f(f"fk_{table}_organisation_id")),
        sa.ForeignKeyConstraint(
            ["organisation_id", "created_by"],
            ["users.organisation_id", "users.id"],
            name=op.f(f"fk_{table}_organisation_id_created_by"),
        ),
        sa.UniqueConstraint("organisation_id", "id", name=op.f(f"uq_{table}_organisation_id_id")),
        sa.CheckConstraint(_in("provider", PROVIDERS), name="provider"),
    ]


def upgrade() -> None:
    op.create_table(
        "model_settings",
        *_entity(
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("model_id", sa.String(), nullable=False),
            sa.Column("base_url", sa.String(), server_default="", nullable=False),
            sa.Column("context_tokens", sa.Integer(), nullable=False),
            sa.Column("input_usd_per_million", sa.Numeric(12, 6), nullable=False),
            sa.Column("output_usd_per_million", sa.Numeric(12, 6), nullable=False),
            sa.Column("max_run_cost_usd", sa.Numeric(12, 6), nullable=False),
        ),
        *_common("model_settings"),
        sa.UniqueConstraint(
            "organisation_id", "version_no", name=op.f("uq_model_settings_organisation_id_version_no")
        ),
    )
    op.create_table(
        "provider_keys",
        *_entity(sa.Column("locked_key", sa.LargeBinary(), nullable=False)),
        *_common("provider_keys"),
        sa.UniqueConstraint("organisation_id", "provider", name=op.f("uq_provider_keys_organisation_id_provider")),
    )
    for table, rights in (("model_settings", "SELECT, INSERT"), ("provider_keys", "SELECT, INSERT, DELETE")):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_isolation ON {table} "
            f"USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG})"
        )
        op.execute(f"GRANT {rights} ON {table} TO onduai_app")


def downgrade() -> None:
    op.drop_table("provider_keys")
    op.drop_table("model_settings")
