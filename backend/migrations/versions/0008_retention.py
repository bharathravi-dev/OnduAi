"""deleting old data after a set time, off until an admin turns it on"""

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels = None
depends_on = None

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"


def _entity(table: str, *columns: sa.Column) -> list[sa.schema.SchemaItem]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        *columns,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"], name=op.f(f"fk_{table}_organisation_id")),
        sa.UniqueConstraint("organisation_id", "id", name=op.f(f"uq_{table}_organisation_id_id")),
    ]


# The application role cannot delete append-only rows, and still cannot. It can only ask for this one fixed job, and the
# job itself reads whether an admin allowed it. It runs as the owner, whom row-level security does not hold back, so
# EVERY statement below names the organisation.
PURGE = """
CREATE FUNCTION purge_old_data(preview_days integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  org uuid := NULLIF(current_setting('app.organisation_id', true), '')::uuid;
  days integer := preview_days;
  choice retention_settings%ROWTYPE;
  cutoff timestamptz;
  old uuid[];   -- companies
  opps uuid[];
  drafts uuid[];
  runs uuid[];
  counts jsonb := '{}';
  n bigint;
BEGIN
  IF org IS NULL THEN RAISE EXCEPTION 'no organisation is set'; END IF;
  IF days IS NULL THEN
    PERFORM pg_advisory_xact_lock(hashtext(org || '-old-data'));
    SELECT * INTO choice FROM retention_settings WHERE organisation_id = org ORDER BY version_no DESC LIMIT 1;
    -- One day passes after each choice, so a mistake can still be taken back.
    IF NOT FOUND OR NOT choice.enabled OR choice.created_at > now() - interval '24 hours' THEN RETURN NULL; END IF;
    IF EXISTS (SELECT 1 FROM retention_runs WHERE organisation_id = org AND created_at > now() - interval '20 hours')
      THEN RETURN NULL; END IF;
    LOCK TABLE agent_executions IN SHARE ROW EXCLUSIVE MODE;  -- no run starts during the deletion
    IF EXISTS (SELECT 1 FROM agent_executions WHERE organisation_id = org AND (status IN ('RUNNING', 'RETRYING')
               OR (status = 'QUEUED' AND COALESCE(snapshot->>'kind', '') <> 'WATCH'))) THEN RETURN NULL; END IF;
    days := choice.days;
  END IF;
  IF days NOT BETWEEN 30 AND 3650 THEN RAISE EXCEPTION 'data is kept for 30 to 3650 days'; END IF;
  cutoff := now() - make_interval(days => days);

  BEGIN  -- a preview does the same work and takes it back at the end of this block
    -- A company is old when nothing about it changed since the cutoff. Watched companies, and those with a talk that
    -- is open or won, stay.
    SELECT COALESCE(array_agg(c.id), '{}') INTO old FROM companies c
    WHERE c.organisation_id = org AND c.updated_at < cutoff
      AND NOT EXISTS (SELECT 1 FROM watchlists w WHERE w.organisation_id = org AND w.company_id = c.id AND w.active)
      AND NOT EXISTS (SELECT 1 FROM leads l WHERE l.organisation_id = org AND l.company_id = c.id
                      AND l.updated_at >= cutoff)
      AND NOT EXISTS (SELECT 1 FROM claims k WHERE k.organisation_id = org AND k.company_id = c.id
                      AND k.updated_at >= cutoff)
      AND NOT EXISTS (SELECT 1 FROM buying_signals s WHERE s.organisation_id = org AND s.company_id = c.id
                      AND GREATEST(s.updated_at, s.last_seen_at) >= cutoff)
      AND NOT EXISTS (SELECT 1 FROM contacts p WHERE p.organisation_id = org AND p.company_id = c.id
                      AND p.updated_at >= cutoff)
      AND NOT EXISTS (
        SELECT 1 FROM opportunities o WHERE o.organisation_id = org AND o.company_id = c.id AND (
          o.updated_at >= cutoff
          OR EXISTS (SELECT 1 FROM opportunity_scores x WHERE x.organisation_id = org AND x.opportunity_id = o.id
                     AND x.created_at >= cutoff)
          OR EXISTS (SELECT 1 FROM feedback f WHERE f.organisation_id = org AND f.opportunity_id = o.id
                     AND f.created_at >= cutoff)
          OR EXISTS (SELECT 1 FROM outreach_drafts d WHERE d.organisation_id = org AND d.opportunity_id = o.id
                     AND d.updated_at >= cutoff)
          OR EXISTS (SELECT 1 FROM conversations v WHERE v.organisation_id = org AND v.opportunity_id = o.id
                     AND (v.stage <> 'LOST' OR v.updated_at >= cutoff))));

    SELECT COALESCE(array_agg(id), '{}') INTO opps FROM opportunities
      WHERE organisation_id = org AND company_id = ANY(old);
    SELECT COALESCE(array_agg(id), '{}') INTO drafts FROM outreach_drafts
      WHERE organisation_id = org AND opportunity_id = ANY(opps);

    DELETE FROM feedback WHERE organisation_id = org AND opportunity_id = ANY(opps);
    DELETE FROM conversation_events e USING conversations v WHERE e.organisation_id = org AND v.organisation_id = org
      AND e.conversation_id = v.id AND v.opportunity_id = ANY(opps);
    DELETE FROM conversations WHERE organisation_id = org AND opportunity_id = ANY(opps);
    DELETE FROM approvals WHERE organisation_id = org AND target_id = ANY(drafts);
    DELETE FROM outreach_drafts WHERE organisation_id = org AND id = ANY(drafts);
    UPDATE opportunities SET current_score_id = NULL WHERE organisation_id = org AND id = ANY(opps);
    DELETE FROM opportunity_scores WHERE organisation_id = org AND opportunity_id = ANY(opps);
    DELETE FROM opportunities WHERE organisation_id = org AND id = ANY(opps);
    DELETE FROM buying_signals WHERE organisation_id = org AND company_id = ANY(old);
    DELETE FROM claims WHERE organisation_id = org AND company_id = ANY(old);
    DELETE FROM contacts WHERE organisation_id = org AND company_id = ANY(old);
    DELETE FROM watchlists WHERE organisation_id = org AND company_id = ANY(old);
    DELETE FROM leads WHERE organisation_id = org AND company_id = ANY(old);
    -- "Do not contact" is kept, with the company's name, or the promise would be forgotten.
    DELETE FROM companies c WHERE c.organisation_id = org AND c.id = ANY(old)
      AND NOT EXISTS (SELECT 1 FROM suppression_entries s WHERE s.organisation_id = org AND s.company_id = c.id);
    GET DIAGNOSTICS n = ROW_COUNT;
    counts := counts || jsonb_build_object('companies', n, 'opportunities', cardinality(opps),
                                           'drafts', cardinality(drafts));

    -- A run whose results are gone loses its details. Its row stays: when, by whom, and what it cost.
    DELETE FROM claims k USING agent_executions r WHERE k.organisation_id = org AND r.organisation_id = org
      AND k.execution_id = r.id AND k.company_id IS NULL AND r.finished_at < cutoff;
    SELECT COALESCE(array_agg(r.id), '{}') INTO runs FROM agent_executions r
    WHERE r.organisation_id = org AND r.finished_at < cutoff AND NOT r.snapshot ? 'detailsDeletedAt'
      AND NOT EXISTS (SELECT 1 FROM claims k WHERE k.organisation_id = org AND k.execution_id = r.id)
      AND NOT EXISTS (SELECT 1 FROM opportunity_scores x WHERE x.organisation_id = org AND x.execution_id = r.id);
    DELETE FROM jobs j USING agent_tasks k WHERE j.organisation_id = org AND k.organisation_id = org
      AND j.task_id = k.id AND k.execution_id = ANY(runs);
    DELETE FROM agent_tool_calls j USING agent_tasks k WHERE j.organisation_id = org AND k.organisation_id = org
      AND j.task_id = k.id AND k.execution_id = ANY(runs);
    DELETE FROM agent_tasks WHERE organisation_id = org AND execution_id = ANY(runs);
    DELETE FROM execution_events WHERE organisation_id = org AND execution_id = ANY(runs);
    UPDATE agent_executions SET snapshot = (snapshot - 'picked') || jsonb_build_object('detailsDeletedAt', now())
      WHERE organisation_id = org AND id = ANY(runs);
    counts := counts || jsonb_build_object('runs', cardinality(runs));

    DELETE FROM evidence e WHERE e.organisation_id = org AND e.updated_at < cutoff AND e.retrieved_at < cutoff
      AND NOT EXISTS (SELECT 1 FROM claim_evidence x WHERE x.organisation_id = org AND x.evidence_id = e.id)
      AND NOT EXISTS (SELECT 1 FROM capability_evidence x WHERE x.organisation_id = org AND x.evidence_id = e.id)
      AND NOT EXISTS (SELECT 1 FROM opportunity_evidence x WHERE x.organisation_id = org AND x.evidence_id = e.id)
      AND NOT EXISTS (SELECT 1 FROM outreach_draft_evidence x WHERE x.organisation_id = org AND x.evidence_id = e.id)
      AND NOT EXISTS (SELECT 1 FROM contacts x WHERE x.organisation_id = org AND x.evidence_id = e.id);
    GET DIAGNOSTICS n = ROW_COUNT;
    counts := counts || jsonb_build_object('sources', n);

    -- A withdrawn document loses its text. The worker then deletes its file. Its vectors went when it was withdrawn.
    WITH gone AS (
      DELETE FROM knowledge_chunks k USING knowledge_documents d WHERE k.organisation_id = org
        AND d.organisation_id = org AND k.document_id = d.id AND d.status = 'REVOKED' AND d.updated_at < cutoff
      RETURNING d.id)
    SELECT count(DISTINCT id) INTO n FROM gone;
    counts := counts || jsonb_build_object('documents', n);

    DELETE FROM notifications WHERE organisation_id = org AND (created_at < cutoff OR target_id = ANY(old || drafts));
    GET DIAGNOSTICS n = ROW_COUNT;
    counts := counts || jsonb_build_object('notices', n);

    IF preview_days IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE = 'OD001'; END IF;
  EXCEPTION WHEN SQLSTATE 'OD001' THEN NULL;
  END;

  IF preview_days IS NULL THEN
    INSERT INTO retention_runs (organisation_id, settings_id, cutoff, counts)
      VALUES (org, choice.id, cutoff, counts);
    INSERT INTO audit_logs (organisation_id, action, entity_type, entity_id, decision, trace_id, metadata)
      VALUES (org, 'DELETE_OLD_DATA', 'retention_settings', choice.id, 'ALLOW',
              replace(gen_random_uuid()::text, '-', ''), jsonb_build_object('days', days) || counts);
  END IF;
  RETURN counts;
END $$
"""


def upgrade() -> None:
    op.create_table(
        "retention_settings",
        *_entity(
            "retention_settings",
            sa.Column("created_by", sa.Uuid(), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("days", sa.Integer(), nullable=False),
        ),
        sa.ForeignKeyConstraint(
            ["organisation_id", "created_by"],
            ["users.organisation_id", "users.id"],
            name=op.f("fk_retention_settings_organisation_id_created_by"),
        ),
        sa.UniqueConstraint(
            "organisation_id", "version_no", name=op.f("uq_retention_settings_organisation_id_version_no")
        ),
        sa.CheckConstraint("days BETWEEN 30 AND 3650", name="days"),
    )
    op.create_table(
        "retention_runs",
        *_entity(
            "retention_runs",
            sa.Column("settings_id", sa.Uuid(), nullable=False),
            sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
            sa.Column("counts", sa.dialects.postgresql.JSONB(), nullable=False),
        ),
        sa.ForeignKeyConstraint(
            ["organisation_id", "settings_id"],
            ["retention_settings.organisation_id", "retention_settings.id"],
            name=op.f("fk_retention_runs_organisation_id_settings_id"),
        ),
    )
    for table, rights in (("retention_settings", "SELECT, INSERT"), ("retention_runs", "SELECT")):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_isolation ON {table} "
            f"USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG})"
        )
        op.execute(f"GRANT {rights} ON {table} TO onduai_app")
    # The worker finds out which organisations asked for deletion.
    op.execute(
        "CREATE POLICY retention_settings_queue ON retention_settings FOR SELECT "
        "USING (current_setting('app.job_queue', true) = 'on')"
    )
    op.execute(PURGE)
    op.execute("REVOKE ALL ON FUNCTION purge_old_data(integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION purge_old_data(integer) TO onduai_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION purge_old_data(integer)")
    op.drop_table("retention_runs")
    op.drop_table("retention_settings")
