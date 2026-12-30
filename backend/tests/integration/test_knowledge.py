import io
import time
import uuid

import pytest
from sqlalchemy import select

from app.db import tenant_session
from app.knowledge.index import KnowledgeIndex
from app.models import tables as t
from app.seed import fixed_id
from app.tools.gateway import Gateway
from app.tools.internal import InternalAdapter

ORG, OTHER = fixed_id("org"), fixed_id("org:other")
TEXT = """# Cloud engineering
Our team moves online shops to containers and runs them on Kubernetes.

# Healthcare
We hold the fictional certification ZX-9001 for patient record software.

# Catering
The office kitchen serves lunch at noon.
"""


@pytest.fixture
def index(engine, settings, embedder):
    index = KnowledgeIndex(engine, settings, embedder)
    while index.run_next():
        pass
    return index


@pytest.fixture
def add(client, sign_in, index):
    def add(text=TEXT, approve=True):
        headers = sign_in("ADMIN")
        text += f"\n\n# Reference\n{uuid.uuid4().hex}\n"  # a new file each time
        form = {"file": (io.BytesIO(text.encode()), "../../services.md"), "title": "Fictional services"}
        made = client.post("/api/v1/knowledge/documents", data=form, headers=headers)
        assert made.status_code == 202, made.get_json()
        document = made.get_json()
        if approve:
            url = f"/api/v1/knowledge/documents/{document['id']}/approve"
            reply = client.post(url, json={"version": 1, "reason": "Checked"}, headers=headers)
            assert reply.status_code == 200, reply.get_json()
            document = reply.get_json()
            assert index.run_next()
        return document

    return add


def found(index, query, org=ORG, limit=3):
    return [(str(h.chunk.document_id), h.chunk.heading_path) for h in index.search(org, query, limit)]


def test_search_finds_meaning_and_exact_names(index, add, client, sign_in):
    document = add()
    assert found(index, "migrate an e-commerce platform to the cloud")[0][1] == ["Cloud engineering"]
    assert found(index, "ZX-9001")[0][1] == ["Healthcare"]
    listed = client.get("/api/v1/knowledge/documents", headers=sign_in("VIEWER")).get_json()["items"]
    row = next(d for d in listed if d["id"] == document["id"])
    assert row["chunks"] == row["searchableChunks"] == 4


def test_draft_is_not_searchable(index, add):
    document = add(approve=False)
    assert not index.run_next()
    assert document["id"] not in {d for d, _h in found(index, "Kubernetes containers", limit=30)}


def test_withdrawn_document_disappears_at_once_and_its_evidence_is_revoked(
    index, add, client, sign_in, engine, settings, make_task
):
    document = add()
    gateway = Gateway(engine, settings, [InternalAdapter(engine, index)])
    version = str(fixed_id("capabilities:1"))
    ctx = make_task(agent="AG-008", snapshot={"capabilityVersionId": version})
    args = {"query": "Kubernetes containers", "capabilityVersionId": version, "limit": 30}
    before = gateway.call(ctx, "search_knowledge_base", args)
    assert before.ok and before.evidence_ids
    url = f"/api/v1/knowledge/documents/{document['id']}/withdraw"
    headers = sign_in("ADMIN")
    assert client.post(url, json={"version": 1, "reason": "Old"}, headers=headers).status_code == 409
    assert client.post(url, json={"version": 2, "reason": "Old"}, headers=headers).status_code == 200
    shown = client.get(f"/api/v1/knowledge/documents/{document['id']}", headers=headers).get_json()
    assert (shown["status"], shown["decisionReason"]) == ("REVOKED", "Old")
    assert shown["preview"][0]["text"]
    # The index has not been cleaned yet, but PostgreSQL already refuses the text.
    assert document["id"] not in {d for d, _h in found(index, "Kubernetes containers", limit=30)}
    with tenant_session(engine, ORG) as session:
        query = select(t.Evidence.permission_status).where(t.Evidence.document_id == uuid.UUID(document["id"]))
        assert set(session.scalars(query)) == {"REVOKED"}
    assert index.run_next()
    count = index._client.count(index.collection, count_filter=_of(document["id"]))
    assert count.count == 0


def _of(document):
    from qdrant_client import models

    return models.Filter(must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=document))])


def test_another_organisation_finds_nothing(index, add):
    add()
    assert index.search(OTHER, "Kubernetes containers", 30) == []


def test_index_can_be_rebuilt_from_postgresql(index, add, engine, settings, embedder):
    document = add()
    index._client.delete_collection(index.collection)
    with tenant_session(engine, ORG) as session:
        session.add(t.IndexOutbox(organisation_id=ORG, document_id=uuid.UUID(document["id"]), operation="UPSERT"))
    fresh = KnowledgeIndex(engine, settings, embedder)
    assert fresh.run_next()
    assert found(fresh, "Kubernetes containers", limit=1) == [(document["id"], ["Cloud engineering"])]


def test_a_new_search_model_indexes_every_document_again(index, add, engine, settings, embedder):
    kept, withdrawn = add(), add()
    other = KnowledgeIndex(engine, settings, embedder)
    # The same vectors under another name stand in for another model.
    other.version, other.collection = "other-model:384", f"knowledge_other_{uuid.uuid4().hex}"
    try:
        assert found(other, "Kubernetes containers") == []
        assert other.queue_outdated() >= 2
        assert other.queue_outdated() == 0  # a second worker that starts now adds nothing
        with tenant_session(engine, ORG) as session:
            chunks = select(t.KnowledgeChunk.index_status).where(t.KnowledgeChunk.document_id == uuid.UUID(kept["id"]))
            assert set(session.scalars(chunks)) == {"PENDING"}
        while other.run_next():
            pass
        assert kept["id"] in {d for d, _h in found(other, "Kubernetes containers", limit=30)}
        assert other.queue_outdated() == 0
        with tenant_session(engine, ORG) as session:
            document = session.get_one(t.KnowledgeDocument, uuid.UUID(withdrawn["id"]))
            document.status = document.permission_status = "REVOKED"
            session.add(t.IndexOutbox(organisation_id=ORG, document_id=document.id, operation="DELETE"))
        assert other.run_next()
        for collection in (index.collection, other.collection):  # no vector of it stays, whichever model made it
            assert index._client.count(collection, count_filter=_of(withdrawn["id"])).count == 0
    finally:
        index.queue_outdated()
        while index.run_next():
            pass
        index._client.delete_collection(other.collection)


def test_a_lost_index_is_built_again_when_a_worker_starts(index, add, engine, settings, embedder):
    document = add()
    index._client.delete_collection(index.collection)
    fresh = KnowledgeIndex(engine, settings, embedder)
    assert fresh.queue_outdated() >= 1
    while fresh.run_next():
        pass
    assert document["id"] in {d for d, _h in found(fresh, "Kubernetes containers", limit=30)}


def test_failed_indexing_is_tried_again(engine, settings, add, index):
    class Broken:
        def passages(self, texts):
            raise RuntimeError

    document = add(approve=False)
    with tenant_session(engine, ORG) as session:
        session.get_one(t.KnowledgeDocument, uuid.UUID(document["id"])).status = "APPROVED"
        session.add(t.IndexOutbox(organisation_id=ORG, document_id=uuid.UUID(document["id"]), operation="UPSERT"))
    assert KnowledgeIndex(engine, settings, Broken()).run_next()
    assert not index.run_next()  # it waits before the next try
    time.sleep(2.1)
    assert index.run_next()
    with tenant_session(engine, ORG) as session:
        row = session.scalars(select(t.IndexOutbox).where(t.IndexOutbox.document_id == uuid.UUID(document["id"]))).one()
        assert (row.status, row.attempts, row.last_error) == ("DONE", 2, None)


def test_upload_rules(client, sign_in, add):
    def post(role, name, content):
        form = {"file": (io.BytesIO(content), name), "title": "x"}
        return client.post("/api/v1/knowledge/documents", data=form, headers=sign_in(role)).status_code

    assert post("SALES", "a.md", b"text") == 403
    assert post("ADMIN", "a.exe", b"text") == 422
    assert post("ADMIN", "a.md", b"") == 422
    assert post("ADMIN", "a.txt", b"x " * 6_000_000) == 413
    content = uuid.uuid4().hex.encode()
    assert post("ADMIN", "a.md", content) == post("ADMIN", "a.md", content) == 202


def test_uploaded_names_never_choose_the_path(add, settings, engine):
    from pathlib import Path

    document = add(approve=False)
    with tenant_session(engine, ORG) as session:
        key = session.get_one(t.KnowledgeDocument, uuid.UUID(document["id"])).storage_key
    assert (Path(settings.file_dir) / key).is_file()
    assert key.startswith(f"{ORG}/") and ".." not in key
