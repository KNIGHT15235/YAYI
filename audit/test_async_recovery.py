"""Offline resume checks with real ORM filters and an in-memory checkpoint."""
import copy
import importlib
import unittest
from contextlib import ExitStack, aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models.knowledge import KnowledgeBase
from service.deep_research_v2 import graph as graph_module
from test_runtime_improvements import fixture

router = importlib.import_module("router.research_router")


class LocalResumeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        engine = create_engine("sqlite:///:memory:")
        stack.callback(engine.dispose)
        KnowledgeBase.__table__.create(engine)
        self.db = stack.enter_context(Session(engine))
        self.owner = SimpleNamespace(id=uuid4())
        self.original_id = uuid4()
        self.db.add_all([
            KnowledgeBase(id=self.original_id, user_id=self.owner.id, name="renamed"),
            KnowledgeBase(id=uuid4(), user_id=self.owner.id, name="original"),
        ])
        self.db.commit()
        self.state = {
            "session_id": "resume-test", "query": "offline", "phase": "analyzing",
            "_next_step": "re_researching", "search_local": True, "kb_name": "original",
            "knowledge_base_id": str(self.original_id), "iteration": 2, "max_iterations": 3,
            "review_extension_rounds": 1, "science_retrieval": {"requests_used": 7},
            "research_profile": {"mode": "science"},
        }
        self.full = {"status": "paused", "state_json": self.state, "query": "offline"}
        self.lease = Mock(release=AsyncMock())
        self.lease.acquire = AsyncMock(return_value=self.lease)
        self.checkpoints = Mock(load_full_checkpoint=Mock(return_value=self.full),
                                save_checkpoint=Mock(return_value="saved"))
        self.service = Mock()
        for name, value in (
            ("authorize_research_session", None), ("ResearchLease", self.lease),
            ("get_checkpoint_service", self.checkpoints), ("get_research_service_v2", self.service),
            ("clear_cancel_flag", None), ("_response", "stream"),
        ):
            stack.enter_context(patch.object(router, name, return_value=value))

    async def resume(self, request=None):
        return await router.resume_research("resume-test", self.owner, self.db, request)

    async def assert_refused(self, status, request=None):
        before = copy.deepcopy(self.full)
        with self.assertRaises(HTTPException) as error:
            await self.resume(request)
        self.assertEqual(error.exception.status_code, status)
        self.assertEqual(self.full, before)
        self.checkpoints.save_checkpoint.assert_not_called()
        self.service.research.assert_not_called()
        self.lease.release.assert_awaited()

    async def test_renamed_library_keeps_original_id_and_budget_when_name_is_reused(self):
        before = copy.deepcopy(self.state)
        self.assertEqual(await self.resume(), "stream")
        saved = self.checkpoints.save_checkpoint.call_args
        self.assertEqual(saved.args[1], {**before, "kb_name": "renamed"})
        self.assertEqual(saved.kwargs["status"], "running")
        self.assertEqual(self.state, before)
        self.lease.release.assert_not_awaited()

    async def test_deleted_library_does_not_fall_back_to_reused_name(self):
        self.state["knowledge_base_id"] = str(uuid4())  # Original row no longer exists.
        await self.assert_refused(404)

    async def test_lost_ownership_also_blocks_manual_extension_before_saving(self):
        self.db.get(KnowledgeBase, self.original_id).user_id = uuid4()
        self.db.commit()
        self.full["status"] = "completed"
        self.state.update(phase="completed", _next_step="completed", final_report="existing")
        await self.assert_refused(404, router.ResumeResearchRequest(additional_iterations=1))

    async def test_collection_name_collision_still_rejected(self):
        self.db.add(KnowledgeBase(user_id=uuid4(), name="RENAMED"))
        self.db.commit()
        await self.assert_refused(409)

    async def test_legacy_snapshot_recovers_id_from_consistent_evidence(self):
        self.state.pop("knowledge_base_id")
        identity = {"knowledge_base_id": str(self.original_id)}
        self.state.update(evidence_ledger={"a": identity, "b": {"source_type": "web"}},
                          papers=[{"document_versions": [identity]}])
        await self.resume()
        saved = self.checkpoints.save_checkpoint.call_args.args[1]
        self.assertEqual(saved["knowledge_base_id"], str(self.original_id))
        self.assertEqual(saved["kb_name"], "renamed")

    async def test_name_alone_or_invalid_id_is_not_an_identity(self):
        self.state.pop("knowledge_base_id")
        await self.assert_refused(409)
        self.state["knowledge_base_id"] = "broken"
        await self.assert_refused(409)

    async def test_mixed_libraries_are_rejected_even_with_a_valid_saved_id(self):
        self.state["evidence_ledger"] = {"e": {"knowledge_base_id": str(uuid4())}}
        await self.assert_refused(409)

    async def test_malformed_legacy_evidence_is_not_silently_discarded(self):
        self.state["papers"] = [{"document_versions": ["unparseable"]}]
        await self.assert_refused(409)

    async def test_interruption_cannot_be_used_to_request_more_rounds(self):
        await self.assert_refused(400, router.ResumeResearchRequest(additional_iterations=1))

    async def test_invalid_or_different_session_state_cannot_overwrite_a_checkpoint(self):
        for state in ({}, {"query": "lost phase"}, {**self.state, "session_id": "other"}):
            self.full["state_json"] = state
            await self.assert_refused(409)

    async def test_completed_recheck_preserves_report_history_and_caps_extra_rounds(self):
        self.full["status"] = "completed"
        self.state.update(phase="completed", _next_step="completed", final_report="existing")
        await self.assert_refused(400)
        await self.assert_refused(400, router.ResumeResearchRequest(additional_iterations=2))
        await self.resume(router.ResumeResearchRequest(additional_iterations=1))
        saved = self.checkpoints.save_checkpoint.call_args.args[1]
        self.assertEqual(saved["review_history"][0]["state"], self.state)
        self.assertEqual(saved["review_extension_rounds"], 2)
        self.assertEqual(saved["max_iterations"], 4)
        self.assertEqual(saved["science_retrieval"], {"requests_used": 7})
        self.assertEqual(saved["_next_step"], "reviewing")
        self.assertEqual(saved["kb_name"], "renamed")


class PhaseResumeTests(unittest.IsolatedAsyncioTestCase):
    @patch.object(graph_module, "is_research_cancelled", return_value=False)
    async def test_conflict_review_reuses_only_unchanged_charts_and_persists_trace(self, _cancelled):
        for changed in (False, True):
            with self.subTest(changed=changed):
                graph, state, calls = fixture(science=True)
                self.assertEqual(state["decision_trace"], [])
                state.update(phase="analyzing", _next_step="analyzing", iteration=1,
                             analysis_continuation="revising", reanalysis_claim_ids=["c1"],
                             claims=[{"claim_id": "c1"}], charts=[{"id": "years"}],
                             corpus_statistics={"year_distribution": {"2025": 1}})
                state["decision_trace"].append({"node": "review", "outcome": "reanalyze"})

                def analyze(saved):
                    saved.pop("reanalysis_claim_ids")
                    if changed:
                        saved["corpus_statistics"]["year_distribution"]["2025"] = 2
                    saved["decision_trace"].append({"node": "analysis", "outcome": "pass"})

                graph.data_analyst.action = analyze
                events = [e async for e in graph._run_simplified(state)]
                self.assertEqual(calls, ["data_analyst"] + (["wizard"] if changed else []) + ["writer", "critic"])
                self.assertEqual([e["phase"] for e in events if e["type"] == "phase"],
                                 ["analyzing", "revising", "reviewing"])
                saved = graph.checkpoint_service.load_checkpoint()
                self.assertEqual(saved["decision_trace"], state["decision_trace"])
                self.assertEqual(events[-1]["decision_trace"], saved["decision_trace"])
                self.assertEqual(events[-1]["node_timings"], saved["node_timings"])
                self.assertEqual(len(saved["node_timings"]), len(calls))
                self.assertTrue(all(step["duration_ms"] >= 0 and step["status"] == "returned"
                                    for step in saved["node_timings"]))
                self.assertEqual(saved["charts"], [{"id": "years"}])

    @patch.object(graph_module, "is_research_cancelled", return_value=False)
    async def test_disconnect_before_terminal_commit_does_not_repeat_review(self, _cancelled):
        graph, state, calls = fixture(science=True)
        state.update(phase="reviewing", _next_step="reviewing", final_report="ready",
                     science_retrieval={"requests_used": 9}, iteration=2)
        async with aclosing(graph._run_simplified(state)) as events:
            async for event in events:
                if event["type"] == "checkpoint_saved":
                    break
        snapshot = graph.checkpoint_service.load_full_checkpoint()
        self.assertEqual(snapshot["status"], "paused")
        self.assertEqual(snapshot["state_json"]["_next_step"], "completed")
        tail = [e async for e in graph.run("ignored", state["session_id"], resume=True)]
        self.assertEqual(calls, ["critic"])
        self.assertEqual(tail[-1]["type"], "research_complete")
        final = graph.checkpoint_service.load_full_checkpoint()
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["state_json"]["science_retrieval"]["requests_used"], 9)
        self.assertEqual(final["state_json"]["iteration"], 2)
