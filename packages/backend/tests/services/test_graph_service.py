"""Service-level tests for the collection knowledge-graph build (Phase 5)."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.db.models import (
    Collection,
    CollectionInsight,
    Pdf,
    PdfCollection,
    PdfSummary,
)
from app.services import graph_service, insight_service, openalex_client


class _FakeSessionCtx:
    """Async context manager yielding the shared test session (never closes)."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_):
        return False


def _sim_vec() -> list[float]:
    """Even positions set — identical between two papers => cosine 1.0."""
    return [1.0 if i % 2 == 0 else 0.0 for i in range(1024)]


def _orthogonal_vec() -> list[float]:
    """Odd positions set — cosine 0 against _sim_vec (below the 0.40 floor)."""
    return [0.0 if i % 2 == 0 else 1.0 for i in range(1024)]


@pytest.mark.asyncio
class TestRunGraphBuild:
    def _patch_session(self, monkeypatch, db_session):
        def _fake():
            return _FakeSessionCtx(db_session)

        # Both run_graph_build and the shared _mark_failed use SessionLocal.
        monkeypatch.setattr(graph_service, "SessionLocal", _fake)
        monkeypatch.setattr(insight_service, "SessionLocal", _fake)
        monkeypatch.setattr(db_session, "commit", db_session.flush)
        # Default: no network. Individual tests override as needed.
        monkeypatch.setattr(
            openalex_client, "fetch_works_by_dois", AsyncMock(return_value={})
        )
        monkeypatch.setattr(
            openalex_client, "fetch_works_batch", AsyncMock(return_value=[])
        )

    async def _seed(self, db_session, test_user, specs, name="Graph"):
        """Seed a collection of member papers.

        Each spec is a dict with optional keys: title, doi, embedding,
        openalex_id, referenced_openalex_ids, tldr, has_summary (default True).
        """
        collection = Collection(user_id=test_user.id, name=name)
        db_session.add(collection)
        await db_session.flush()
        pdfs = []
        for i, spec in enumerate(specs):
            pdf = Pdf(
                user_id=test_user.id,
                title=spec.get("title", f"Paper {i}"),
                filename=f"g{i}-{uuid.uuid4().hex[:8]}.pdf",
                doi=spec.get("doi"),
            )
            db_session.add(pdf)
            await db_session.flush()
            pc = PdfCollection(pdf_id=pdf.id, collection_id=collection.id)
            if spec.get("added_at") is not None:
                pc.added_at = spec["added_at"]
            db_session.add(pc)
            if spec.get("has_summary", True):
                db_session.add(
                    PdfSummary(
                        pdf_id=pdf.id,
                        user_id=test_user.id,
                        status="complete",
                        tldr=spec.get("tldr", f"tldr {i}"),
                        paper_embedding=spec.get("embedding"),
                        openalex_id=spec.get("openalex_id"),
                        referenced_openalex_ids=spec.get("referenced_openalex_ids"),
                    )
                )
            pdfs.append(pdf)
        await db_session.flush()
        return collection, pdfs

    async def _seed_graph_row(self, db_session, collection, test_user):
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="graph",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        return row

    async def _run_and_reload(self, db_session, collection, test_user):
        await graph_service.run_graph_build(collection.id, test_user.id)
        result = await db_session.execute(
            select(CollectionInsight).where(
                CollectionInsight.collection_id == collection.id,
                CollectionInsight.kind == "graph",
            )
        )
        return result.scalar_one()

    async def test_semantic_edges_and_flags(self, db_session, test_user, monkeypatch):
        self._patch_session(monkeypatch, db_session)
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": "A", "embedding": _sim_vec()},
                {"title": "B", "embedding": _sim_vec()},
                {"title": "C", "embedding": _orthogonal_vec()},
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "complete"
        assert fresh.progress_pct == 100
        payload = fresh.payload
        assert payload["paper_count"] == 3
        assert payload["total_members"] == 3
        assert payload["truncated"] is False
        assert payload["no_embedding_count"] == 0
        assert payload["no_refs_count"] == 3
        assert all(n["has_embedding"] for n in payload["nodes"])
        assert all(not n["has_refs"] for n in payload["nodes"])

        a_id, b_id, c_id = (str(p.id) for p in pdfs)
        semantic = {
            frozenset((e["source"], e["target"]))
            for e in payload["edges"]
            if e["type"] == "semantic"
        }
        # A~B are identical (cosine 1.0); C is orthogonal (cosine 0 < floor).
        assert frozenset((a_id, b_id)) in semantic
        assert frozenset((a_id, c_id)) not in semantic
        assert frozenset((b_id, c_id)) not in semantic

    async def test_cites_and_shared_edges(self, db_session, test_user, monkeypatch):
        self._patch_session(monkeypatch, db_session)
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {
                    "title": "A",
                    "embedding": _sim_vec(),
                    "openalex_id": "WA",
                    "referenced_openalex_ids": ["WB", "S1", "S2"],
                },
                {
                    "title": "B",
                    "embedding": _sim_vec(),
                    "openalex_id": "WB",
                    "referenced_openalex_ids": ["S1", "S2"],
                },
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "complete"
        a_id, b_id = (str(p.id) for p in pdfs)
        edges = fresh.payload["edges"]
        cites = [e for e in edges if e["type"] == "cites"]
        shared = [e for e in edges if e["type"] == "shared"]
        # A cites B: B.openalex_id 'WB' is in A's referenced set (directed A->B).
        assert any(e["source"] == a_id and e["target"] == b_id for e in cites)
        # Shared refs {S1,S2}: jaccard = 2/3 >= 0.15 (undirected).
        assert any(
            frozenset((e["source"], e["target"])) == frozenset((a_id, b_id))
            for e in shared
        )
        assert all(n["has_refs"] for n in fresh.payload["nodes"])
        assert fresh.payload["no_refs_count"] == 0

    async def test_citing_another_copy_of_a_paper_counts(
        self, db_session, test_user, monkeypatch
    ):
        self._patch_session(monkeypatch, db_session)
        title = "Attention Is All You Need"
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": title, "openalex_id": "W1", "referenced_openalex_ids": []},
                {
                    "title": "BERT",
                    "openalex_id": "W2",
                    "referenced_openalex_ids": ["W9", "W8", "W1"],
                },
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)
        copy = openalex_client.OpenAlexWork("W9", title="Attention is all you need.")
        other = openalex_client.OpenAlexWork("W8", title="Attention")
        monkeypatch.setattr(
            openalex_client, "fetch_works_batch", AsyncMock(return_value=[copy, other])
        )

        fresh = await self._run_and_reload(db_session, collection, test_user)

        attention, bert = pdfs
        (edge,) = [e for e in fresh.payload["edges"] if e["type"] == "cites"]
        assert (edge["source"], edge["target"]) == (str(bert.id), str(attention.id))
        stored = await db_session.scalar(
            select(PdfSummary.referenced_openalex_ids).where(
                PdfSummary.pdf_id == bert.id
            )
        )
        assert stored == ["W1", "W8"]

    async def test_backfill_populates_refs_and_cites(
        self, db_session, test_user, monkeypatch
    ):
        self._patch_session(monkeypatch, db_session)
        # A has a DOI but no openalex_id yet; B is already resolved as 'WB'.
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": "A", "embedding": _sim_vec(), "doi": "10.1/a"},
                {
                    "title": "B",
                    "embedding": _sim_vec(),
                    "openalex_id": "WB",
                    "referenced_openalex_ids": [],
                },
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        work = SimpleNamespace(openalex_id="WA", referenced_works=["WB"])
        monkeypatch.setattr(
            openalex_client,
            "fetch_works_by_dois",
            AsyncMock(return_value={"10.1/a": work}),
        )

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "complete"
        a_id, b_id = (str(p.id) for p in pdfs)
        cites = [e for e in fresh.payload["edges"] if e["type"] == "cites"]
        # After backfill A.referenced_openalex_ids == ['WB'] -> A cites B.
        assert any(e["source"] == a_id and e["target"] == b_id for e in cites)
        # A's summary row was written and cached.
        row_a = (
            await db_session.execute(
                select(PdfSummary).where(PdfSummary.pdf_id == pdfs[0].id)
            )
        ).scalar_one()
        assert row_a.openalex_id == "WA"
        assert row_a.referenced_openalex_ids == ["WB"]

    async def test_truncation_keeps_most_recent(
        self, db_session, test_user, monkeypatch
    ):
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(graph_service.settings, "GRAPH_MAX_NODES", 2)
        # Stagger added_at explicitly: now() is fixed per transaction, so
        # without this all rows tie and the desc ordering is unexercised.
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": "oldest", "embedding": _sim_vec(), "added_at": base},
                {
                    "title": "middle",
                    "embedding": _sim_vec(),
                    "added_at": base + timedelta(minutes=1),
                },
                {
                    "title": "newest",
                    "embedding": _sim_vec(),
                    "added_at": base + timedelta(minutes=2),
                },
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "complete"
        assert fresh.payload["total_members"] == 3
        assert fresh.payload["paper_count"] == 2
        assert fresh.payload["truncated"] is True
        assert len(fresh.payload["nodes"]) == 2
        # The two MOST-RECENTLY-added papers are kept (order_by added_at desc);
        # the oldest is dropped. This fails if the ordering flips to asc.
        kept_ids = {n["id"] for n in fresh.payload["nodes"]}
        assert kept_ids == {str(pdfs[1].id), str(pdfs[2].id)}

    async def test_node_without_embedding_flagged_and_isolated(
        self, db_session, test_user, monkeypatch
    ):
        self._patch_session(monkeypatch, db_session)
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": "A", "embedding": _sim_vec()},
                {"title": "B", "embedding": _sim_vec()},
                {"title": "C"},  # summary row but no embedding
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "complete"
        assert fresh.payload["no_embedding_count"] == 1
        c_id = str(pdfs[2].id)
        c_node = next(n for n in fresh.payload["nodes"] if n["id"] == c_id)
        assert c_node["has_embedding"] is False
        semantic = [e for e in fresh.payload["edges"] if e["type"] == "semantic"]
        assert all(c_id not in (e["source"], e["target"]) for e in semantic)

    async def test_failure_marks_failed(self, db_session, test_user, monkeypatch):
        self._patch_session(monkeypatch, db_session)
        collection, _ = await self._seed(
            db_session,
            test_user,
            [
                {"title": "A", "embedding": _sim_vec(), "doi": "10.1/a"},
                {"title": "B", "embedding": _sim_vec()},
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        # A non-HTTP error escapes fetch_backfill_works' httpx guard and trips
        # the outer failure path.
        monkeypatch.setattr(
            openalex_client,
            "fetch_works_by_dois",
            AsyncMock(side_effect=RuntimeError("boom")),
        )

        fresh = await self._run_and_reload(db_session, collection, test_user)
        assert fresh.status == "failed"
        assert fresh.error_message is not None

    async def test_edges_bounded_to_kept_nodes_when_truncated(
        self, db_session, test_user, monkeypatch
    ):
        # All three papers share an identical embedding, so without the
        # node_ids bind the pairs SQL would emit edges touching the dropped
        # (oldest) node. Every edge endpoint must be a kept node id.
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(graph_service.settings, "GRAPH_MAX_NODES", 2)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        collection, pdfs = await self._seed(
            db_session,
            test_user,
            [
                {"title": "oldest", "embedding": _sim_vec(), "added_at": base},
                {
                    "title": "middle",
                    "embedding": _sim_vec(),
                    "added_at": base + timedelta(minutes=1),
                },
                {
                    "title": "newest",
                    "embedding": _sim_vec(),
                    "added_at": base + timedelta(minutes=2),
                },
            ],
        )
        await self._seed_graph_row(db_session, collection, test_user)

        fresh = await self._run_and_reload(db_session, collection, test_user)
        kept_ids = {n["id"] for n in fresh.payload["nodes"]}
        assert str(pdfs[0].id) not in kept_ids  # oldest dropped
        for e in fresh.payload["edges"]:
            assert e["source"] in kept_ids
            assert e["target"] in kept_ids


class TestPruneSharedEdges:
    """Per-node top-k pruning of shared-reference edges (Task 12)."""

    def test_keeps_strongest_per_node(self):
        a, b, c = "a", "b", "c"
        edges = [
            {"source": a, "target": b, "type": "shared", "weight": 0.9},
            {"source": a, "target": c, "type": "shared", "weight": 0.8},
            {"source": b, "target": c, "type": "shared", "weight": 0.7},
        ]
        pruned = graph_service._prune_shared_edges(edges, top_k=1)
        pairs = {(e["source"], e["target"]) for e in pruned}
        # a-b is a's & b's top-1; a-c is c's top-1; b-c is nobody's top-1.
        assert (a, b) in pairs
        assert (a, c) in pairs
        assert (b, c) not in pairs
        assert len(pruned) == 2


class TestSelectSemanticEdges:
    """Pure top-k selection logic (no DB / no canvas)."""

    def test_top_k_keeps_strongest_per_node(self):
        a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        rows = [
            SimpleNamespace(pdf_a_id=a, pdf_b_id=b, similarity=0.9),
            SimpleNamespace(pdf_a_id=a, pdf_b_id=c, similarity=0.8),
            SimpleNamespace(pdf_a_id=b, pdf_b_id=c, similarity=0.7),
        ]
        edges = graph_service._select_semantic_edges(rows, {a, b, c}, top_k=1)
        pairs = {frozenset((e["source"], e["target"])) for e in edges}
        # A->B is the top choice of both A and B; A->C is C's top choice.
        assert frozenset((str(a), str(b))) in pairs
        assert frozenset((str(a), str(c))) in pairs
        # B->C is nobody's top-1, so it is pruned.
        assert frozenset((str(b), str(c))) not in pairs
        assert len(edges) == 2

    def test_pairs_touching_dropped_nodes_ignored(self):
        a, b, dropped = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        rows = [
            SimpleNamespace(pdf_a_id=a, pdf_b_id=b, similarity=0.9),
            SimpleNamespace(pdf_a_id=a, pdf_b_id=dropped, similarity=0.95),
        ]
        edges = graph_service._select_semantic_edges(rows, {a, b}, top_k=5)
        pairs = {frozenset((e["source"], e["target"])) for e in edges}
        assert pairs == {frozenset((str(a), str(b)))}
