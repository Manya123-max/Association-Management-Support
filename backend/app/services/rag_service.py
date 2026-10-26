import os
import math
import uuid
import hashlib
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
    from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
    HAS_QDRANT = True
except ImportError:
    HAS_QDRANT = False

from app.config import settings

logger = logging.getLogger("rag_service")
logger.setLevel(logging.INFO)

COLLECTION_NAME = "knowledge_base"
VECTOR_DIM = 128


def compute_text_embedding(text: str, dim: int = VECTOR_DIM) -> List[float]:
    """
    Computes a deterministic normalized dense embedding vector of dimension `dim`
    from text tokens and token bigrams.
    """
    vec = [0.0] * dim
    clean_text = (text or "").lower().strip()
    if not clean_text:
        return vec

    words = [w for w in clean_text.split() if len(w) > 2]
    for w in words:
        h = int(hashlib.sha256(w.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 1.0

    for i in range(len(words) - 1):
        bg = f"{words[i]}_{words[i+1]}"
        h = int(hashlib.sha256(bg.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 0.5

    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0:
        vec = [round(x / norm, 6) for x in vec]
    return vec


class RAGService:
    """
    Trustworthy, Multi-Tenant Scoped RAG Pipeline:
    - Enforces strict metadata validation on ingestion (source_doc_id, project_id, source_type).
    - Prevents stale chunks via deterministic update & deletion.
    - Applies Qdrant metadata filters before retrieval (no cross-tenant leakage).
    - Never falls back to unrestricted global retrieval on zero matches.
    - Accurately distinguishes retrieval failures (e.g. Qdrant down) from empty search results.
    - Grounds answers strictly in retrieved source records with real citations.
    """

    def __init__(self, client: Optional[Any] = None):
        self._custom_client = client
        self._cached_client = None

    def get_client(self) -> Any:
        """Returns the Qdrant client or creates one using configuration."""
        if self._custom_client:
            return self._custom_client
        if self._cached_client:
            return self._cached_client

        if not HAS_QDRANT:
            raise RuntimeError("qdrant_client is not installed in the environment")

        host = os.getenv("QDRANT_HOST") or settings.qdrant_host or "localhost"
        port = int(os.getenv("QDRANT_PORT") or settings.qdrant_port or 6333)

        client = QdrantClient(host=host, port=port, timeout=5)
        self._cached_client = client
        return client

    def ensure_collection(self, collection_name: str = COLLECTION_NAME) -> None:
        """Ensures the vector collection exists with the required vector dimensions."""
        client = self.get_client()
        collections_res = client.get_collections()
        existing = [c.name for c in collections_res.collections]
        if collection_name not in existing:
            client.create_collection(
                collection_name=collection_name,
                vectors_config=qmodels.VectorParams(
                    size=VECTOR_DIM,
                    distance=qmodels.Distance.COSINE
                )
            )
            # Create payload index on project_id for fast scoped filtering
            try:
                client.create_payload_index(
                    collection_name=collection_name,
                    field_name="project_id",
                    field_schema=qmodels.PayloadSchemaType.KEYWORD
                )
            except Exception as idx_err:
                logger.debug(f"[RAGService] Payload index notice: {idx_err}")

    def validate_metadata(self, doc: Dict[str, Any]) -> None:
        """
        Validates metadata required by the ownership and provenance model.
        Fails closed if ownership or identity fields are missing.
        """
        required_fields = ["source_doc_id", "project_id", "source_type", "title", "content"]
        missing = [f for f in required_fields if not doc.get(f) or not str(doc[f]).strip()]
        if missing:
            raise ValueError(
                f"Metadata validation failed: missing required ownership/provenance fields: {', '.join(missing)}"
            )

    def ingest_document(self, doc: Dict[str, Any], collection_name: str = COLLECTION_NAME) -> Dict[str, Any]:
        """
        Ingests a document with validated ownership metadata into Qdrant.
        Deletes any prior chunks for this source_doc_id + project_id before indexing.
        """
        self.validate_metadata(doc)
        self.ensure_collection(collection_name)
        client = self.get_client()

        source_doc_id = str(doc["source_doc_id"]).strip()
        project_id = str(doc["project_id"]).strip()
        source_type = str(doc["source_type"]).strip()
        title = str(doc["title"]).strip()
        content = str(doc["content"]).strip()
        external_id = str(doc.get("external_id") or source_doc_id).strip()
        version = str(doc.get("version") or datetime.now(timezone.utc).isoformat())

        # Clean existing chunks to prevent stale or duplicate records
        self.delete_document(source_doc_id, project_id, collection_name=collection_name)

        # Chunk content if necessary (500 chars with 100 overlap)
        chunks = []
        chunk_size = 500
        overlap = 100
        if len(content) <= chunk_size:
            chunks.append(content)
        else:
            start = 0
            while start < len(content):
                end = min(start + chunk_size, len(content))
                chunks.append(content[start:end])
                if end == len(content):
                    break
                start += chunk_size - overlap

        points = []
        for idx, chunk_text in enumerate(chunks):
            chunk_embedding_text = f"{title}\n{chunk_text}"
            vector = compute_text_embedding(chunk_embedding_text)
            point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{project_id}_{source_doc_id}_{idx}"))

            payload = {
                "source_doc_id": source_doc_id,
                "project_id": project_id,
                "source_type": source_type,
                "external_id": external_id,
                "title": title,
                "content": chunk_text,
                "chunk_index": idx,
                "total_chunks": len(chunks),
                "version": version,
                "ingestion_status": "indexed",
                "ingested_at": datetime.now(timezone.utc).isoformat()
            }
            points.append(qmodels.PointStruct(id=point_id, vector=vector, payload=payload))

        client.upsert(collection_name=collection_name, points=points)
        logger.info(f"[RAGService] Successfully indexed {len(points)} chunks for doc {source_doc_id} under project {project_id}")

        return {
            "source_doc_id": source_doc_id,
            "project_id": project_id,
            "chunks_indexed": len(points),
            "status": "indexed",
            "version": version
        }

    def delete_document(self, source_doc_id: str, project_id: str, collection_name: str = COLLECTION_NAME) -> bool:
        """
        Deletes all chunks belonging to source_doc_id strictly scoped to project_id.
        """
        if not source_doc_id or not project_id:
            return False

        try:
            client = self.get_client()
            client.delete(
                collection_name=collection_name,
                points_selector=qmodels.FilterSelector(
                    filter=qmodels.Filter(
                        must=[
                            qmodels.FieldCondition(
                                key="source_doc_id",
                                match=qmodels.MatchValue(value=source_doc_id)
                            ),
                            qmodels.FieldCondition(
                                key="project_id",
                                match=qmodels.MatchValue(value=project_id)
                            )
                        ]
                    )
                )
            )
            return True
        except Exception as e:
            logger.debug(f"[RAGService] delete_document notice: {e}")
            return False

    def search(
        self,
        query: str,
        project_id: str,
        top_k: int = 5,
        score_threshold: float = 0.25,
        collection_name: str = COLLECTION_NAME
    ) -> Dict[str, Any]:
        """
        Executes a project-scoped similarity search.
        Enforces project boundary: never retrieves chunks belonging to other projects.
        Never falls back to unrestricted global search if project search returns 0 results.
        Truthfully distinguishes retrieval failures (e.g. database unreachable) from empty results.
        """
        if not project_id or not str(project_id).strip():
            raise ValueError("project_id is required for scoped retrieval. Unscoped global retrieval is prohibited.")

        clean_project = str(project_id).strip()
        query_vector = compute_text_embedding(query)

        try:
            client = self.get_client()
            self.ensure_collection(collection_name)

            scoped_filter = qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="project_id",
                        match=qmodels.MatchValue(value=clean_project)
                    )
                ]
            )

            if hasattr(client, "query_points"):
                query_res = client.query_points(
                    collection_name=collection_name,
                    query=query_vector,
                    query_filter=scoped_filter,
                    limit=top_k,
                    score_threshold=score_threshold
                )
                hits = query_res.points
            else:
                hits = client.search(
                    collection_name=collection_name,
                    query_vector=query_vector,
                    query_filter=scoped_filter,
                    limit=top_k,
                    score_threshold=score_threshold
                )

            if not hits:
                return {
                    "status": "empty",
                    "project_id": clean_project,
                    "query": query,
                    "records": [],
                    "total_found": 0
                }

            records = []
            for hit in hits:
                payload = hit.payload or {}
                # Security double-check: verify payload project_id matches filter
                if payload.get("project_id") != clean_project:
                    continue

                records.append({
                    "source_doc_id": payload.get("source_doc_id"),
                    "project_id": payload.get("project_id"),
                    "source_type": payload.get("source_type"),
                    "external_id": payload.get("external_id"),
                    "title": payload.get("title"),
                    "content": payload.get("content"),
                    "chunk_index": payload.get("chunk_index"),
                    "version": payload.get("version"),
                    "score": round(float(hit.score), 4)
                })

            return {
                "status": "success" if records else "empty",
                "project_id": clean_project,
                "query": query,
                "records": records,
                "total_found": len(records)
            }

        except Exception as err:
            logger.warning(f"[RAGService] Vector database retrieval failure: {err}")
            return {
                "status": "retrieval_failed",
                "project_id": clean_project,
                "query": query,
                "records": [],
                "total_found": 0,
                "error": str(err)
            }

    def generate_grounded_response(
        self,
        query: str,
        project_id: str,
        top_k: int = 5,
        collection_name: str = COLLECTION_NAME
    ) -> Dict[str, Any]:
        """
        Synthesizes an answer strictly from retrieved source content.
        Preserves provenance by citing only real retrieved documents.
        Returns explicit 'no_evidence' when no relevant documents are found.
        Returns explicit 'retrieval_failed' when Qdrant is unavailable.
        Never fabricates citations, Jira keys, Salesforce IDs, or general rules.
        """
        retrieval = self.search(query, project_id, top_k=top_k, collection_name=collection_name)

        if retrieval["status"] == "retrieval_failed":
            return {
                "status": "retrieval_failed",
                "answer": "Knowledge retrieval failed: unable to query vector database.",
                "citations": [],
                "has_evidence": False,
                "error": retrieval.get("error")
            }

        if retrieval["status"] == "empty" or not retrieval["records"]:
            return {
                "status": "no_evidence",
                "answer": f"Insufficient evidence in project '{project_id}' knowledge base to resolve this query.",
                "citations": [],
                "has_evidence": False
            }

        records = retrieval["records"]
        citations = []
        evidence_points = []
        seen_docs = set()

        for r in records:
            doc_id = r["source_doc_id"]
            if doc_id not in seen_docs:
                seen_docs.add(doc_id)
                citations.append({
                    "source_doc_id": doc_id,
                    "title": r["title"],
                    "project_id": r["project_id"],
                    "source_type": r["source_type"],
                    "relevance_score": r["score"]
                })
            evidence_points.append(f"[{r['source_type']} | {doc_id}] {r['title']}: {r['content']}")

        context_block = "\n".join(evidence_points)
        answer = (
            f"Based on verified knowledge base records for project {project_id}:\n"
            f"{context_block}"
        )

        return {
            "status": "success",
            "answer": answer,
            "citations": citations,
            "has_evidence": True,
            "sources_count": len(citations)
        }


rag_service = RAGService()
