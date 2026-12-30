"""let the worker claim jobs and index work of every organisation"""

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Only these tables: their rows hold IDs and timing. The worker then opens a session for the row's organisation.
    for table in ("jobs", "index_outbox"):
        op.execute(
            f"CREATE POLICY {table}_queue ON {table} USING (current_setting('app.job_queue', true) = 'on') "
            "WITH CHECK (current_setting('app.job_queue', true) = 'on')"
        )
    op.execute("CREATE INDEX ix_jobs_leased ON jobs (lease_expires_at) WHERE status = 'LEASED'")


def downgrade() -> None:
    op.execute("DROP INDEX ix_jobs_leased")
    op.execute("DROP POLICY index_outbox_queue ON index_outbox")
    op.execute("DROP POLICY jobs_queue ON jobs")
