"""The search index in Qdrant. It can be deleted and rebuilt: PostgreSQL stays the only source of truth."""

import logging
import re
import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from qdrant_client import QdrantClient, models
from sqlalchemy import Engine, func, or_, select, update

from app.config import Settings
from app.db import queue_session, tenant_session
from app.models import tables as t
from app.services.locks import lock

log = logging.getLogger("onduai.index")
CANDIDATES = 30
BATCH = 64
MAX_ATTEMPTS = 5


class Embedder:
    """FastEmbed models, loaded once on first use. They run on this machine."""

    def __init__(self, settings: Settings):
        self._settings, self._lock, self._loaded = settings, threading.Lock(), False

    def load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            from fastembed import SparseTextEmbedding, TextEmbedding
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            cache = self._settings.model_cache_dir
            self._dense = TextEmbedding(self._settings.embedding_model, cache_dir=cache)
            self._sparse = SparseTextEmbedding("Qdrant/bm25", cache_dir=cache)
            self._rerank = TextCrossEncoder(self._settings.rerank_model, cache_dir=cache)
            self._loaded = True

    def passages(self, texts: list[str]) -> list[dict[str, Any]]:
        self.load()
        pairs = zip(self._dense.passage_embed(texts), self._sparse.passage_embed(texts), strict=True)
        return [{"dense": d.tolist(), "words": models.SparseVector(**s.as_object())} for d, s in pairs]

    def query(self, text: str) -> tuple[list[float], models.SparseVector]:
        self.load()
        dense = next(iter(self._dense.query_embed(text))).tolist()
        return dense, models.SparseVector(**next(iter(self._sparse.query_embed(text))).as_object())

    def rank(self, query: str, texts: list[str]) -> list[float]:
        self.load()
        return list(self._rerank.rerank(query, texts))


@dataclass(frozen=True)
class Hit:
    chunk: t.KnowledgeChunk
    title: str
    score: float


class KnowledgeIndex:
    def __init__(self, engine: Engine, settings: Settings, embedder: Embedder | None = None):
        self._engine, self._settings = engine, settings
        self._embedder = embedder or Embedder(settings)
        self._client = QdrantClient(url=settings.qdrant_url, timeout=10)
        # A different model gets its own collection, so vectors of two models never mix.
        self.version = f"{settings.embedding_model}:{settings.embedding_dimension}"
        self.collection = "knowledge_" + re.sub(r"[^a-z0-9]+", "_", self.version.lower())
        self._ready = False

    def warm_up(self) -> bool:
        """Download and load the models before the first search needs them."""
        self._embedder.load()
        log.info("search models are ready")
        return True

    # --- Writing ---------------------------------------------------------------------------------

    def queue_outdated(self) -> int:
        """Queue every document whose vectors come from another model, or are gone. Called when a worker starts."""
        gone = not self._client.collection_exists(self.collection)
        with queue_session(self._engine) as session:
            # Every document that was ever indexed has a row here, so this finds each organisation that has documents.
            organisations = session.scalars(select(t.IndexOutbox.organisation_id).distinct()).all()
        return sum(self._queue_outdated(organisation, gone) for organisation in organisations)

    def _queue_outdated(self, organisation_id: uuid.UUID, gone: bool) -> int:
        waiting = select(t.IndexOutbox.document_id).where(t.IndexOutbox.status == "PENDING")
        old = t.KnowledgeChunk.index_status == "INDEXED"
        if not gone:
            old &= t.KnowledgeChunk.embedding_version.is_distinct_from(self.version)
        with tenant_session(self._engine, organisation_id) as session:
            lock(session, organisation_id, "reindex")  # two workers may start together
            documents = session.scalars(
                select(t.KnowledgeDocument.id)
                .where(
                    t.KnowledgeDocument.status == "APPROVED",
                    t.KnowledgeDocument.permission_status == "ALLOWED",
                    t.KnowledgeDocument.id.not_in(waiting),
                    t.KnowledgeDocument.id.in_(
                        select(t.KnowledgeChunk.document_id).where(or_(old, t.KnowledgeChunk.index_status == "FAILED"))
                    ),
                )
                .with_for_update()
            ).all()
            for document in documents:
                session.add(t.IndexOutbox(organisation_id=organisation_id, document_id=document, operation="UPSERT"))
            session.execute(
                update(t.KnowledgeChunk)
                .where(t.KnowledgeChunk.document_id.in_(documents))
                .values(index_status="PENDING")  # the documents page shows that they are not searchable yet
            )
        return len(documents)

    def run_next(self) -> bool:
        """Do one waiting index change. Order does not matter: the document's current state decides."""
        with queue_session(self._engine) as session:
            row = session.scalars(
                select(t.IndexOutbox)
                .where(t.IndexOutbox.status == "PENDING", t.IndexOutbox.run_after <= func.now())
                .order_by(t.IndexOutbox.run_after)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if row is None:
                return False
            row.attempts += 1
            row.run_after = datetime.now(UTC) + timedelta(minutes=5)  # if this worker dies, another tries again
            item, organisation, document, attempt = row.id, row.organisation_id, row.document_id, row.attempts
        try:
            self._apply(organisation, document)
            values: dict[str, Any] = {"status": "DONE", "last_error": None}
        except Exception as exc:
            log.exception("indexing failed")
            wait = datetime.now(UTC) + timedelta(seconds=2**attempt)
            values = {"last_error": type(exc).__name__, "run_after": wait}
            if attempt >= MAX_ATTEMPTS:
                values["status"] = "FAILED"
                with tenant_session(self._engine, organisation) as session:
                    session.execute(
                        update(t.KnowledgeChunk)
                        .where(t.KnowledgeChunk.document_id == document, t.KnowledgeChunk.index_status == "PENDING")
                        .values(index_status="FAILED")
                    )
        with queue_session(self._engine) as session:
            session.execute(update(t.IndexOutbox).where(t.IndexOutbox.id == item).values(**values))
        return True

    def _apply(self, organisation_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self._prepare()
        with tenant_session(self._engine, organisation_id) as session:
            document = session.get_one(t.KnowledgeDocument, document_id)
            wanted = _usable(document)
            chunks = session.scalars(
                select(t.KnowledgeChunk)
                .where(t.KnowledgeChunk.document_id == document_id)
                .order_by(t.KnowledgeChunk.chunk_no)
            ).all()
        if wanted:
            for start in range(0, len(chunks), BATCH):
                self._put(organisation_id, chunks[start : start + BATCH])
        with tenant_session(self._engine, organisation_id) as session:
            # Read again under a lock: it may have been withdrawn while it was being embedded.
            document = session.scalars(
                select(t.KnowledgeDocument).where(t.KnowledgeDocument.id == document_id).with_for_update()
            ).one()
            keep = _usable(document)
            if not keep:
                match = models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))
                for name in self._collections():  # also vectors that an earlier model made
                    self._client.delete(name, models.FilterSelector(filter=models.Filter(must=[match])), wait=True)
            if keep and not wanted:
                raise RuntimeError("the document was approved again during indexing")
            session.execute(
                update(t.KnowledgeChunk)
                .where(t.KnowledgeChunk.document_id == document_id)
                .values(index_status="INDEXED" if keep else "REMOVED", embedding_version=self.version if keep else None)
            )

    def _put(self, organisation_id: uuid.UUID, chunks: Iterable[t.KnowledgeChunk]) -> None:
        batch = list(chunks)
        vectors = self._embedder.passages([_with_headings(c) for c in batch])
        points = [
            models.PointStruct(
                id=str(c.id),
                vector=vector,
                payload={"organisation_id": str(organisation_id), "document_id": str(c.document_id)},
            )
            for c, vector in zip(batch, vectors, strict=True)
        ]
        self._client.upsert(self.collection, points, wait=True)

    def _collections(self) -> list[str]:
        return [c.name for c in self._client.get_collections().collections if c.name.startswith("knowledge_")]

    def _prepare(self) -> None:
        if self._ready:
            return
        if not self._client.collection_exists(self.collection):
            try:
                self._client.create_collection(
                    self.collection,
                    vectors_config={
                        "dense": models.VectorParams(
                            size=self._settings.embedding_dimension, distance=models.Distance.COSINE
                        )
                    },
                    sparse_vectors_config={"words": models.SparseVectorParams(modifier=models.Modifier.IDF)},
                )
            except Exception:
                if not self._client.collection_exists(self.collection):  # another worker may have made it first
                    raise
        keyword = models.PayloadSchemaType.KEYWORD
        self._client.create_payload_index(
            self.collection,
            "organisation_id",
            models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
        )
        self._client.create_payload_index(self.collection, "document_id", keyword)
        self._ready = True

    # --- Searching -------------------------------------------------------------------------------

    def search(
        self, organisation_id: uuid.UUID, query: str, limit: int, documents: list[uuid.UUID] | None = None
    ) -> list[Hit]:
        """Meaning and keyword search together, then a closer second ranking of the best 30."""
        with tenant_session(self._engine, organisation_id) as session:
            approved = select(t.KnowledgeDocument.id).where(t.KnowledgeDocument.status == "APPROVED")
            if session.scalars(approved.limit(1)).first() is None:
                return []
        self._prepare()
        dense, words = self._embedder.query(query)
        own = models.Filter(
            must=[models.FieldCondition(key="organisation_id", match=models.MatchValue(value=str(organisation_id)))]
        )
        if documents:
            chosen = models.MatchAny(any=[str(d) for d in documents])
            own.must = [*own.must, models.FieldCondition(key="document_id", match=chosen)]  # type: ignore[misc]
        found = self._client.query_points(
            self.collection,
            prefetch=[
                models.Prefetch(query=dense, using="dense", filter=own, limit=CANDIDATES),
                models.Prefetch(query=words, using="words", filter=own, limit=CANDIDATES),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            query_filter=own,
            limit=CANDIDATES,
        ).points
        with tenant_session(self._engine, organisation_id) as session:
            # The index may be behind, so only what PostgreSQL still allows is returned.
            rows = session.execute(
                select(t.KnowledgeChunk, t.KnowledgeDocument.title)
                .join(t.KnowledgeDocument, t.KnowledgeDocument.id == t.KnowledgeChunk.document_id)
                .where(
                    t.KnowledgeChunk.id.in_([uuid.UUID(str(p.id)) for p in found]),
                    t.KnowledgeDocument.status == "APPROVED",
                    t.KnowledgeDocument.permission_status == "ALLOWED",
                )
                .order_by(t.KnowledgeChunk.document_id, t.KnowledgeChunk.chunk_no)
            ).all()
        if not rows:
            return []
        scores = self._embedder.rank(query, [_with_headings(chunk) for chunk, _title in rows])
        hits = [Hit(chunk, title, float(s)) for (chunk, title), s in zip(rows, scores, strict=True)]
        return sorted(hits, key=lambda h: -h.score)[:limit]


def _usable(document: t.KnowledgeDocument) -> bool:
    return document.status == "APPROVED" and document.permission_status == "ALLOWED"


def _with_headings(chunk: t.KnowledgeChunk) -> str:
    """The headings give a chunk its context, so they are embedded with the text."""
    return "\n".join([" > ".join(chunk.heading_path), chunk.excerpt]).strip()
