"""Collection knowledge-graph build (Phase 5, C1).

A structural, LLM-free build driven through the ``CollectionInsight`` lifecycle
(``kind='graph'``). It mirrors ``insight_service.run_insight``'s phase/guard
structure — re-checking that the row is still ``generating`` on every DB
re-entry and committing ``progress_pct`` per phase — but does SQL + OpenAlex
only (no LLM, no API-key/quota resolution).

Sessions are short-scoped and are never held across the OpenAlex HTTP backfill
(see ``app/db/engine.py`` on why background tasks must not hold a connection
across a long external await).
"""

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import func, select, text as sql_text, update

from app.core.config import settings
from app.db.engine import SessionLocal
from app.db.models import Citation, Pdf, PdfCollection, PdfSummary
from app.services import openalex_client
from app.services.insight_service import _get_insight_row, _mark_failed

logger = logging.getLogger(__name__)

_KIND = "graph"
_TLDR_MAX_CHARS = 300

# Pairwise cosine similarity self-join over a collection's paper embeddings,
# above a floor (per-node top-k pruning happens in Python). Mirrors
# ``_DUPLICATES_SQL`` but without the title columns. Both endpoints are bounded
# to the kept node ids (``:node_ids``) so a large collection does not compute
# ~O(members^2) cosine pairs on Neon only to discard everything past the
# GRAPH_MAX_NODES cap — the pairs are restricted to the truncated set up front.
_GRAPH_PAIRS_SQL = sql_text(
    """
    SELECT a.pdf_id AS pdf_a_id, b.pdf_id AS pdf_b_id,
           1 - (a.paper_embedding <=> b.paper_embedding) AS similarity
    FROM pdf_summaries a
    JOIN pdf_collections pca ON pca.pdf_id = a.pdf_id
        AND pca.collection_id = :cid
    JOIN pdf_summaries b ON b.user_id = a.user_id
        AND a.pdf_id < b.pdf_id
    JOIN pdf_collections pcb ON pcb.pdf_id = b.pdf_id
        AND pcb.collection_id = :cid
    WHERE a.user_id = :uid
      AND a.pdf_id = ANY(:node_ids)
      AND b.pdf_id = ANY(:node_ids)
      AND a.paper_embedding IS NOT NULL
      AND b.paper_embedding IS NOT NULL
      AND 1 - (a.paper_embedding <=> b.paper_embedding) >= :threshold
    ORDER BY similarity DESC
    """
)


def _select_semantic_edges(pair_rows, node_ids: set, top_k: int) -> list[dict]:
    """Keep each node's ``top_k`` strongest pairs.

    ``pair_rows`` are ``(pdf_a_id, pdf_b_id, similarity)`` rows (a<b), already
    ordered by similarity desc. An edge survives if it is in *either* endpoint's
    top-k, so no arbitrary global threshold decides the density. Pairs touching
    a node outside ``node_ids`` (dropped by truncation) are ignored.
    """
    incident: dict = defaultdict(list)
    pair_sim: dict = {}
    for row in pair_rows:
        a, b, sim = row.pdf_a_id, row.pdf_b_id, float(row.similarity)
        if a not in node_ids or b not in node_ids:
            continue
        key = (a, b)
        pair_sim[key] = sim
        incident[a].append((sim, key))
        incident[b].append((sim, key))

    survivors: set = set()
    for entries in incident.values():
        entries.sort(key=lambda x: x[0], reverse=True)
        for _sim, key in entries[:top_k]:
            survivors.add(key)

    return [
        {
            "source": str(a),
            "target": str(b),
            "type": "semantic",
            "weight": round(pair_sim[(a, b)], 4),
        }
        for a, b in survivors
    ]


def _prune_shared_edges(shared_edges: list[dict], top_k: int) -> list[dict]:
    """Keep each node's ``top_k`` strongest shared-reference edges (by Jaccard).

    Mirrors ``_select_semantic_edges``' per-node top-k so a densely
    co-referencing collection cannot emit an O(n^2) ``shared`` edge set. An edge
    survives if it is in *either* endpoint's top-k; the ``(source, target)`` pair
    is the stable edge key.
    """
    incident: dict = defaultdict(list)
    for e in shared_edges:
        key = (e["source"], e["target"])
        incident[e["source"]].append((e["weight"], key))
        incident[e["target"]].append((e["weight"], key))

    survivors: set = set()
    for entries in incident.values():
        entries.sort(key=lambda x: x[0], reverse=True)
        for _weight, key in entries[:top_k]:
            survivors.add(key)

    return [e for e in shared_edges if (e["source"], e["target"]) in survivors]


def _build_ref_edges(
    nodes: dict, jaccard_floor: float, shared_top_k: int
) -> tuple[list[dict], list[dict]]:
    """Citation + shared-reference edges from cached OpenAlex references.

    - ``cites``: directed A->B where B's ``openalex_id`` is in A's referenced
      set (the not-found sentinel is never a valid target). Uncapped — factual
      and sparse.
    - ``shared``: undirected, Jaccard over the two referenced sets >= floor
      (weight = jaccard), then pruned to each node's ``shared_top_k`` strongest.

    Both edge kinds are emitted even when a pair has both — the frontend toggles
    edge types independently.
    """
    node_list = list(nodes.values())

    # Real (non-sentinel) openalex_id -> node id string, for cites targets.
    openalex_to_id: dict[str, str] = {}
    for n in node_list:
        oid = n["openalex_id"]
        if oid and oid != openalex_client._OPENALEX_NOT_FOUND:
            openalex_to_id[oid] = n["id"]

    ref_sets: dict[str, set] = {
        n["id"]: set(n["referenced_openalex_ids"]) for n in node_list
    }

    citation_edges: list[dict] = []
    for n in node_list:
        src = n["id"]
        for ref in n["referenced_openalex_ids"]:
            tgt = openalex_to_id.get(ref)
            if tgt is not None and tgt != src:
                citation_edges.append(
                    {"source": src, "target": tgt, "type": "cites", "weight": 1.0}
                )

    shared_edges: list[dict] = []
    ids = [n["id"] for n in node_list]
    for i in range(len(ids)):
        a_refs = ref_sets[ids[i]]
        if not a_refs:
            continue
        for j in range(i + 1, len(ids)):
            b_refs = ref_sets[ids[j]]
            if not b_refs:
                continue
            intersection = len(a_refs & b_refs)
            if intersection == 0:
                continue
            jaccard = intersection / len(a_refs | b_refs)
            if jaccard >= jaccard_floor:
                shared_edges.append(
                    {
                        "source": ids[i],
                        "target": ids[j],
                        "type": "shared",
                        "weight": round(jaccard, 4),
                    }
                )
    return citation_edges, _prune_shared_edges(shared_edges, shared_top_k)


async def _use_own_numbers(nodes: dict[uuid.UUID, dict], user_id: uuid.UUID) -> None:
    """Where a paper cites another copy of one that is here, let it cite this one."""
    papers = {
        n["openalex_id"]: (n["title"], n["year"])
        for n in nodes.values()
        if n["openalex_id"] and n["openalex_id"] != openalex_client._OPENALEX_NOT_FOUND
    }
    copies = await openalex_client.find_copies(
        papers, [n["referenced_openalex_ids"] for n in nodes.values()]
    )
    changed: dict[uuid.UUID, list[str]] = {}
    for pdf_id, node in nodes.items():
        old: list[str] = node["referenced_openalex_ids"]
        new = list(dict.fromkeys(copies.get(work) or work for work in old))
        if new != old:
            node["referenced_openalex_ids"] = changed[pdf_id] = new
    if not changed:
        return
    async with SessionLocal() as db:
        for pdf_id, references in changed.items():
            await db.execute(
                update(PdfSummary)
                .where(PdfSummary.pdf_id == pdf_id, PdfSummary.user_id == user_id)
                .values(referenced_openalex_ids=references)
            )
        await db.commit()


async def run_graph_build(collection_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Background task: build the semantic + citation graph for a collection.

    The route has already reserved the ``CollectionInsight(kind='graph')`` row
    as ``status='generating'`` and committed. Each phase re-checks the row is
    still ``generating`` on DB re-entry; any crash marks it ``failed``.
    """
    try:
        # Phase 1: load members (pct 10). Truncate to the most recently added
        # GRAPH_MAX_NODES; extract plain data so no ORM row is held downstream.
        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, _KIND)
            if not row or row.status != "generating":
                return

            member_rows = (
                await db.execute(
                    select(
                        Pdf.id,
                        Pdf.title,
                        Citation.year,
                        func.coalesce(Citation.doi, Pdf.doi),
                        PdfSummary.tldr,
                        PdfSummary.openalex_id,
                        PdfSummary.referenced_openalex_ids,
                        PdfSummary.paper_embedding.isnot(None),
                    )
                    .join(PdfCollection, PdfCollection.pdf_id == Pdf.id)
                    .outerjoin(
                        Citation,
                        (Citation.pdf_id == Pdf.id) & (Citation.user_id == user_id),
                    )
                    .outerjoin(
                        PdfSummary,
                        (PdfSummary.pdf_id == Pdf.id) & (PdfSummary.user_id == user_id),
                    )
                    .where(
                        PdfCollection.collection_id == collection_id,
                        Pdf.user_id == user_id,
                    )
                    .order_by(PdfCollection.added_at.desc())
                )
            ).all()

            total_members = len(member_rows)
            truncated = total_members > settings.GRAPH_MAX_NODES
            kept = member_rows[: settings.GRAPH_MAX_NODES]

            nodes: dict[uuid.UUID, dict] = {}
            for (
                pdf_id,
                title,
                year,
                doi,
                tldr,
                openalex_id,
                referenced_openalex_ids,
                has_embedding,
            ) in kept:
                tldr_text = (tldr or "").strip()
                if len(tldr_text) > _TLDR_MAX_CHARS:
                    tldr_text = tldr_text[:_TLDR_MAX_CHARS]
                nodes[pdf_id] = {
                    "id": str(pdf_id),
                    "pdf_id": pdf_id,
                    "title": title,
                    "year": year,
                    "tldr": tldr_text or None,
                    "doi": doi,
                    "openalex_id": openalex_id,
                    "referenced_openalex_ids": list(referenced_openalex_ids or []),
                    "has_embedding": bool(has_embedding),
                }

            row.progress_pct = 10
            await db.commit()

        # Phase 2: OpenAlex reference backfill (pct 40). Fetch with NO session
        # held; then reopen a short-lived session to write the results.
        targets = openalex_client.select_backfill_targets(
            [(n["pdf_id"], n["doi"], n["openalex_id"]) for n in nodes.values()],
            settings.GRAPH_MAX_NODES,
        )
        if targets:
            works = await openalex_client.fetch_backfill_works(
                [doi for _, doi in targets]
            )
            if works is not None:
                async with SessionLocal() as db:
                    row = await _get_insight_row(db, collection_id, _KIND)
                    if not row or row.status != "generating":
                        return
                    target_ids = [pdf_id for pdf_id, _ in targets]
                    existing = {
                        s.pdf_id: s
                        for s in (
                            await db.execute(
                                select(PdfSummary).where(
                                    PdfSummary.pdf_id.in_(target_ids),
                                    PdfSummary.user_id == user_id,
                                )
                            )
                        ).scalars()
                    }
                    created = openalex_client.apply_backfill_works(
                        db, targets, works, user_id, existing
                    )
                    # Fold the written values back into the in-memory nodes
                    # (read BEFORE commit — attributes are plain Python here).
                    for pdf_id, summary in {**existing, **created}.items():
                        node = nodes.get(pdf_id)
                        if node is not None:
                            node["openalex_id"] = summary.openalex_id
                            node["referenced_openalex_ids"] = list(
                                summary.referenced_openalex_ids or []
                            )
                    row.progress_pct = 40
                    await db.commit()

        await _use_own_numbers(nodes, user_id)

        # Phase 3: semantic edges (pct 70) — pairwise self-join, top-k in Python.
        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, _KIND)
            if not row or row.status != "generating":
                return
            pair_rows = (
                await db.execute(
                    _GRAPH_PAIRS_SQL,
                    {
                        "cid": str(collection_id),
                        "uid": str(user_id),
                        "threshold": settings.GRAPH_SEMANTIC_EDGE_FLOOR,
                        "node_ids": list(nodes.keys()),
                    },
                )
            ).all()
            row.progress_pct = 70
            await db.commit()

        semantic_edges = _select_semantic_edges(
            pair_rows, set(nodes), settings.GRAPH_SEMANTIC_TOP_K
        )

        # Phase 4: citation + shared-ref edges (pure Python, no extra queries).
        citation_edges, shared_edges = _build_ref_edges(
            nodes, settings.GRAPH_SHARED_REF_JACCARD, settings.GRAPH_SHARED_TOP_K
        )
        edges = semantic_edges + citation_edges + shared_edges

        # Phase 5: persist (pct 100).
        node_payload = [
            {
                "id": n["id"],
                "title": n["title"],
                "year": n["year"],
                "tldr": n["tldr"],
                "has_embedding": n["has_embedding"],
                "has_refs": bool(n["referenced_openalex_ids"]),
            }
            for n in nodes.values()
        ]
        payload = {
            "nodes": node_payload,
            "edges": edges,
            "paper_count": len(node_payload),
            "total_members": total_members,
            "truncated": truncated,
            "no_embedding_count": sum(
                1 for n in node_payload if not n["has_embedding"]
            ),
            "no_refs_count": sum(1 for n in node_payload if not n["has_refs"]),
        }

        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, _KIND)
            if not row or row.status != "generating":
                return
            row.status = "complete"
            row.progress_pct = 100
            row.payload = payload
            row.error_message = None
            row.model = None
            row.generated_at = datetime.now(timezone.utc)
            await db.commit()
    except Exception:
        logger.exception("Graph build crashed: collection_id=%s", collection_id)
        await _mark_failed(collection_id, _KIND, "Unexpected graph build failure")
