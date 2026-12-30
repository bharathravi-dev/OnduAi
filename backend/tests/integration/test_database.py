import uuid

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db import sign_in_session, tenant_session
from app.models import tables as t
from app.seed import fixed_id, seed

ORG, OTHER = fixed_id("org"), fixed_id("org:other")


def test_every_table_is_protected_and_the_api_role_cannot_bypass_it(owner_engine):
    with owner_engine.connect() as connection:
        open_tables = connection.scalars(
            text(
                "SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace "
                "AND NOT (relrowsecurity AND relforcerowsecurity)"
            )
        ).all()
        role = connection.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'onduai_app'")
        ).one()
    assert open_tables == ["alembic_version"]
    assert tuple(role) == (False, False)


def test_no_organisation_means_no_rows(engine):
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(t.User)) == 0


def test_one_tenant_cannot_read_change_or_write_for_another(engine):
    with tenant_session(engine, OTHER) as session:
        assert session.scalars(select(t.User.oidc_subject)).all() == ["other|admin"]
        assert session.scalars(select(t.Organisation.slug)).all() == ["other"]
        assert session.get(t.CustomerProfile, fixed_id("icp:1")) is None
        assert session.execute(update(t.User).where(t.User.organisation_id == ORG).values(role="VIEWER")).rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security"), tenant_session(engine, OTHER) as session:
        session.add(
            t.Company(organisation_id=ORG, canonical_domain="x.invalid", legal_name="X", identity_status="PENDING")
        )


def test_a_foreign_key_cannot_point_at_another_tenant(engine):
    with pytest.raises(IntegrityError), tenant_session(engine, OTHER) as session:
        session.add(
            t.Campaign(
                organisation_id=OTHER,
                name="x",
                objective="x",
                icp_id=fixed_id("icp:1"),
                capability_version_id=fixed_id("capabilities:1"),
                scoring_config_id=fixed_id("scoring:1"),
                limits={},
                created_by=fixed_id("user:other"),
            )
        )


def test_tenant_does_not_leak_into_the_next_use_of_a_connection(engine):
    with tenant_session(engine, ORG) as session:
        assert session.scalar(select(func.count()).select_from(t.User)) == 3
    for _ in range(3):
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(t.User)) == 0


def test_sign_in_sees_only_its_own_user(engine):
    with sign_in_session(engine, "demo|sales") as session:
        assert session.scalars(select(t.User.oidc_subject)).all() == ["demo|sales"]
        assert session.scalar(select(func.count()).select_from(t.CustomerProfile)) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE scoring_configs SET weights = weights || '{\"URGENCY\": 15}', recency = '{}' WHERE version_no = 1",
        "UPDATE customer_profiles SET profile = '{}'",
        "UPDATE customer_profiles SET status = 'DRAFT'",
        "DELETE FROM capability_versions",
        "UPDATE capabilities SET description = 'changed'",
        "DELETE FROM capabilities",
    ],
)
def test_approved_versions_cannot_change(engine, statement):
    with pytest.raises(DBAPIError, match="approved and cannot change"), tenant_session(engine, ORG) as session:
        session.execute(text(statement))


@pytest.mark.parametrize("statement", ["UPDATE audit_logs SET action = 'x'", "DELETE FROM opportunity_scores"])
def test_history_is_append_only(engine, statement):
    with pytest.raises(DBAPIError, match="permission denied"), tenant_session(engine, ORG) as session:
        session.execute(text(statement))


@pytest.mark.parametrize(
    "weights",
    [
        {"URGENCY": 100},
        {
            "SERVICE_MATCH": 30,
            "SIGNAL_STRENGTH": 25,
            "ICP_MATCH": 15,
            "URGENCY": 15,
            "CONTACT_ACCESS": 10,
            "EVIDENCE_QUALITY": 10,
        },
    ],
)
def test_weights_must_total_100(engine, weights):
    with pytest.raises(IntegrityError), tenant_session(engine, ORG) as session:
        session.add(t.ScoringConfig(organisation_id=ORG, version_no=99, weights=weights, anchors={}, recency={}))


def test_seeding_twice_changes_nothing(owner_engine):
    with Session(owner_engine) as session, session.begin():
        before = session.scalar(select(func.count()).select_from(t.Capability))
        assert isinstance(seed(session), uuid.UUID)
        assert session.scalar(select(func.count()).select_from(t.Capability)) == before >= 3
