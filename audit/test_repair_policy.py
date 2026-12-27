"""Offline behavioural cases. Model decisions are scripted, routing runs real code."""
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

from test_review_only_pipeline import ROLE, claim, response
from test_science_engine import add_papers, agent, fixture_state
from service.deep_research_v2.repair_policy import claim_search_allowed, conflict_findings, has_conflict
from service.deep_research_v2.science_roles import (
    analyze_science, authorize_review_search, classify_research_gaps, migrate_science_policy,
    review_science, revise_science, scout_science,
)


def draft(text="方法 A 在数据集 X 的 F1 为 82%。"):
    state = fixture_state(1)
    state.update(query="比较方法 A 和 B 在数据集 X 的 F1。", analysis_decision="pass")
    add_papers(state, 1)
    row = claim(state, text)
    task = {"kind": "claim_evidence", "action": "search", "claim_id": row["claim_id"],
            "reason": "用户要求的 F1 缺失", "user_requirement_quote": "F1",
            "query": "method A dataset X F1 evaluation"}
    return state, row, task


class ResearchRepairPolicy(unittest.IsolatedAsyncioTestCase):
    def test_short_quotes_respect_metric_boundaries_and_opt_out(self):
        gap = {"kind": "topic_coverage", "description": "缺少实验信息", "user_requirement_quote": "F1"}
        for question in ("研究 F16 飞机", "不要比较 F1，只梳理方法", "无需给出 F1；只分析原理"):
            with self.subTest(question=question):
                self.assertFalse(classify_research_gaps({"critical_gaps": [gap]}, question)[0])

    async def test_explicit_metric_does_not_require_word_compare(self):
        state, row, task = draft()
        state["query"] = "给出方法 A 在数据集 X 的 F1。"
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, "insufficient", search_tasks=[task])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "re_researching")

    def test_subclaim_conflict_and_bad_location_have_separate_repair_targets(self):
        for key in ("assertion_checks", "location_checks", "evidence_checks"):
            with self.subTest(key=key):
                row = {"verification_status": "insufficient", "review_details": {key: [{"relation": "contradicts"}]}}
                self.assertFalse(claim_search_allowed(row, quantitative=True))
                self.assertEqual(has_conflict(row), key != "location_checks")

    async def test_local_failure_does_not_look_like_empty_results(self):
        state = fixture_state(1)
        state.update(search_web=False, search_local=True, phase="researching")
        scout = agent()
        async def fail(*args, diagnostics, **kwargs):
            diagnostics["error"] = "TimeoutError"
            return []
        scout._execute_local_search = fail
        with self.assertRaisesRegex(RuntimeError, "本地检索服务不可用"):
            await scout_science(scout, state)
        self.assertEqual(state["decision_trace"][-1]["outcome"], "unavailable")
        self.assertEqual(state["phase"], "researching")
        self.assertEqual(state["analysis_search_round"], 0)

    async def test_fallback_is_visible_in_runtime_trace(self):
        state = fixture_state(1)
        state.update(search_web=False, search_local=True, phase="researching")
        scout = agent()
        async def fallback(*args, diagnostics, **kwargs):
            diagnostics.update(warning="保留向量排序", retrieval_method="vector", reranked=False)
            return []
        scout._execute_local_search = fallback
        await scout_science(scout, state)
        self.assertEqual(state["decision_trace"][0]["local"][0]["retrieval_method"], "vector")
        self.assertTrue(any(c.args[1] == "warning" for c in scout.add_message.call_args_list))
        self.assertEqual(state["phase"], "analyzing")

    def test_short_metrics_need_a_real_user_requirement(self):
        for metric in ("F1", "IoU", "AUROC", "AUC", "MAE"):
            gap = {"kind": "required_comparison", "description": "缺少匹配指标",
                   "user_requirement_quote": metric, "search_queries": [metric + " methods"]}
            with self.subTest(metric=metric):
                self.assertEqual(classify_research_gaps({"critical_gaps": [gap]}, "比较 " + metric)[2],
                                 [metric + " methods"])
                self.assertFalse(classify_research_gaps({"critical_gaps": [gap]}, "概述这些方法")[0])

    async def test_rephrased_previously_searched_requirement_goes_to_revision(self):
        state, row, task = draft()
        state["analysis_search_history"] = [{"query": "different keywords", "user_requirement_quote": "F1"}]
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, "insufficient", search_tasks=[task])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "revising")
        self.assertEqual(state["skipped_review_searches"][0]["reason"], "already_searched_requirement")
        self.assertEqual(state["decision_trace"][-1]["outcome"], "revise")
        self.assertFalse(state.get("review_search_history"))

    async def test_new_need_can_search_only_once_and_cannot_reopen_pre_draft_loop(self):
        state, row, task = draft()
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, "insufficient", search_tasks=[task])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "re_researching")
        state = migrate_science_policy(json.loads(json.dumps(state)))
        self.assertFalse(authorize_review_search(agent(), state, [{**task, "query": "new search"}]))
        with patch("service.deep_research_v2.science_retrieval.collect_scientific_evidence",
                   new_callable=AsyncMock):
            await scout_science(agent(), state)
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value={"critical_gaps": [{"kind": "required_comparison", "description": "缺少 F1",
                                                     "user_requirement_quote": "F1"}]}):
            await analyze_science(agent(), state)
        self.assertEqual(state["analysis_continuation"], "revising")
        self.assertEqual(state["analysis_search_round"], 0)
        self.assertEqual(state["review_search_round"], 1)
        self.assertEqual(state["iteration"], 1)
        self.assertEqual([r["outcome"] for r in state["decision_trace"]], ["retrieve", "supplement", "degraded"])

    async def test_writer_invented_ranking_does_not_become_a_research_goal(self):
        state, row, task = draft("方法 A 在所有数据集上均领先。")
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, "insufficient", search_tasks=[task])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "revising")
        self.assertFalse(state.get("review_search_history"))

    async def test_no_query_for_the_generated_answer_and_no_unchanged_revision_loop(self):
        state, row, task = draft()
        task["query"] = "paper confirming method A achieved 82%"
        unchanged = row["claim_text"]
        decision = response(row, "insufficient", search_tasks=[task])
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value=decision):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "revising")
        self.assertFalse(state.get("review_search_history"))
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"revisions": [
                {"claim_id": row["claim_id"], "text": "  ", "evidence_ids": row["evidence_ids"]}]}):
            await revise_science(agent(), state)
        self.assertEqual(state["claims"][0]["claim_text"], unchanged)
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value=decision):
            await review_science(agent(), state)
        self.assertEqual(state["stop_reason"], "no_progress")
        self.assertEqual(state["outcome"], "completed_with_warnings")
        self.assertEqual(state["iteration"], 1)

    async def test_unknown_omission_cannot_make_a_report_pass(self):
        state, row, _ = draft()
        decision = response(row, omitted_sections=[{"section_id": "not-a-section", "user_requirement_quote": "F1"}])
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value=decision):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "review_retry")
        self.assertEqual(state["review_verdict"], "unconfirmed")

    async def test_omission_with_available_evidence_is_a_writing_problem(self):
        state, row, _ = draft()
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, omitted_sections=[{"section_id": "sec_1",
                                                               "user_requirement_quote": "方法 A 和 B"}])):
            await review_science(agent(), state)
        self.assertEqual(state["claim_verification"]["supported"], 1)
        self.assertEqual(state["phase"], "revising")
        self.assertNotEqual(state["review_verdict"], "pass")
        self.assertTrue(state["review_revision_requests"])
        self.assertFalse(state.get("review_search_history"))

    async def test_conflict_is_transmitted_to_analysis_and_revision(self):
        state, row, task = draft()
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value=response(row, "contradicted", search_tasks=[task])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "analyzing")
        self.assertEqual(state["decision_trace"][-1]["outcome"], "reanalyze")
        self.assertFalse(state.get("review_search_history"))
        finding = {"claim_id": row["claim_id"], "decision": "different_settings",
                   "evidence_ids": row["evidence_ids"], "reason": "原文来自不同测试划分"}
        with patch(ROLE + ".json_call", new_callable=AsyncMock,
                   return_value={"critical_gaps": [], "conflict_reviews": [finding]}) as analyst:
            await analyze_science(agent(), state)
        self.assertIn(row["claim_id"], analyst.await_args.args[1])
        self.assertIn(row["reason"], analyst.await_args.args[1])
        self.assertNotIn("reanalysis_claim_ids", state)
        self.assertEqual(state["conflict_reviews"], [finding])
        before = copy.deepcopy(state["claims"])
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"revisions": []}) as writer:
            await revise_science(agent(), state)
        self.assertIn(finding["reason"], writer.await_args.args[1])
        self.assertEqual(state["claims"], before)
        self.assertEqual(state["decision_trace"][-1]["outcome"], "unchanged")
        self.assertFalse(state.get("conflict_reviews"))

    def test_foreign_evidence_cannot_decide_a_conflict(self):
        _, row, _ = draft()
        forged = {"claim_id": row["claim_id"], "evidence_ids": ["alien"],
                  "decision": "incorrect_statement", "reason": "无关依据"}
        self.assertEqual(conflict_findings([row], {"conflict_reviews": [forged]})[0]["decision"], "unresolved")

    async def test_no_generic_second_search_for_source_count_after_analysis(self):
        state, row, _ = draft()
        state["research_profile"]["min_papers"] = 4
        state.update(analysis_decision="degraded", analysis_stop_reason="analysis_budget_exhausted")
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value=response(row)):
            await review_science(agent(), state)
        self.assertEqual(state["outcome"], "completed_with_warnings")
        self.assertFalse(state.get("review_search_history"))
        self.assertEqual(state["decision_trace"][-1]["outcome"], "warning")
        self.assertLess(state["quality_score"], 10)

    async def test_distinct_gaps_keep_their_own_queries(self):
        state, row, _ = draft()
        gaps = [{"description": q, "kind": "topic_coverage", "user_requirement_quote": q,
                 "search_queries": searches} for q, searches in
                [("方法 A", ["A design", "A experiment"]), ("数据集 X", ["X setup"])]]
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value=response(row, critical_gaps=gaps)):
            await review_science(agent(), state)
        self.assertEqual([(x["user_requirement_quote"], x["query"]) for x in state["review_search_tasks"]],
                         [("方法 A", "A design"), ("方法 A", "A experiment"), ("数据集 X", "X setup")])
