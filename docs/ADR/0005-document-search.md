# 5. Document search

2026-12-29. Within the approved design.

- Models run locally through FastEmbed: `BAAI/bge-small-en-v1.5` (384 numbers), BM25 for exact words, and
  `Xenova/ms-marco-MiniLM-L-6-v2` for the second ranking. No document text leaves the machine.
- Chunks are about 350 tokens with 50 shared. Search takes 30 candidates and returns 8.
- PostgreSQL decides what may be returned. Qdrant holds only IDs and vectors and can be rebuilt.
- Added `POST /knowledge/documents/{id}/withdraw`, which the specification does not list, because an approved document
  must also be removable.
