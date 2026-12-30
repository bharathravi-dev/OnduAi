"""row-level security, grants and immutable records"""

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels = None
depends_on = None

# Listed here, not read from the models, so this migration never changes meaning later.
TENANT_TABLES = """
users knowledge_documents knowledge_chunks index_outbox capability_versions capabilities customer_profiles
scoring_configs campaigns companies leads evidence capability_evidence agent_registry agent_executions
agent_tasks jobs agent_tool_calls execution_events claims claim_evidence buying_signals contacts opportunities
opportunity_scores opportunity_campaigns opportunity_evidence outreach_drafts outreach_draft_evidence approvals
watchlists feedback audit_logs suppression_entries plugins plugin_settings
""".split()
APPEND_ONLY = "agent_tool_calls execution_events opportunity_scores feedback audit_logs".split()
VERSIONED = "scoring_configs customer_profiles capability_versions".split()
ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("GRANT USAGE ON SCHEMA public TO onduai_app")
    op.execute("GRANT SELECT ON alembic_version TO onduai_app")  # the readiness check reads it
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_isolation ON {table} "
            f"USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG})"
        )
        rights = "SELECT, INSERT" if table in APPEND_ONLY else "SELECT, INSERT, UPDATE, DELETE"
        op.execute(f"GRANT {rights} ON {table} TO onduai_app")

    op.execute("ALTER TABLE organisations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organisations FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY organisations_own ON organisations FOR SELECT USING (id = {ORG})")
    op.execute("GRANT SELECT ON organisations TO onduai_app")

    # Sign-in happens before the organisation is known: a subject may read its own user rows only.
    op.execute(
        "CREATE POLICY users_sign_in ON users FOR SELECT "
        "USING (oidc_subject = NULLIF(current_setting('app.auth_subject', true), ''))"
    )

    op.execute("""
        CREATE FUNCTION keep_approved_version() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status = 'DRAFT' THEN
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
          END IF;
          IF TG_OP = 'UPDATE' AND NEW.status IN (OLD.status, 'SUPERSEDED')
             AND to_jsonb(NEW) - 'status' - 'updated_at' = to_jsonb(OLD) - 'status' - 'updated_at' THEN
            RETURN NEW;
          END IF;
          RAISE EXCEPTION '% % is approved and cannot change; create a new version', TG_TABLE_NAME, OLD.id;
        END $$""")
    for table in VERSIONED:
        op.execute(
            f"CREATE TRIGGER {table}_keep_approved BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION keep_approved_version()"
        )
    op.execute("""
        CREATE FUNCTION keep_approved_capability() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE version_ids uuid[];
        BEGIN
          version_ids := CASE TG_OP
            WHEN 'INSERT' THEN ARRAY[NEW.capability_version_id]
            WHEN 'DELETE' THEN ARRAY[OLD.capability_version_id]
            ELSE ARRAY[OLD.capability_version_id, NEW.capability_version_id] END;
          IF EXISTS (SELECT 1 FROM capability_versions WHERE id = ANY(version_ids) AND status <> 'DRAFT') THEN
            RAISE EXCEPTION 'capability version is approved and cannot change; create a new version';
          END IF;
          RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END $$""")
    op.execute(
        "CREATE TRIGGER capabilities_keep_approved BEFORE INSERT OR UPDATE OR DELETE ON capabilities "
        "FOR EACH ROW EXECUTE FUNCTION keep_approved_capability()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER capabilities_keep_approved ON capabilities")
    op.execute("DROP FUNCTION keep_approved_capability()")
    for table in VERSIONED:
        op.execute(f"DROP TRIGGER {table}_keep_approved ON {table}")
    op.execute("DROP FUNCTION keep_approved_version()")
    op.execute("DROP POLICY users_sign_in ON users")
    op.execute("DROP POLICY organisations_own ON organisations")
    op.execute("REVOKE ALL ON organisations FROM onduai_app")
    op.execute("ALTER TABLE organisations NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organisations DISABLE ROW LEVEL SECURITY")
    for table in TENANT_TABLES:
        op.execute(f"REVOKE ALL ON {table} FROM onduai_app")
        op.execute(f"DROP POLICY {table}_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON alembic_version FROM onduai_app")
    op.execute("REVOKE USAGE ON SCHEMA public FROM onduai_app")
