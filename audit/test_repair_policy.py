"""Offline behavioural cases. Model decisions are scripted, routing runs real code."""
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

from test_review_only_pipeline import ROLE, claim, response
from test_science_engine import add_papers, agent, fixture_state, review_result
from service.deep_research_v2.manual_review import initialize_manual_review, manual_review_summary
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

    async def test_excluded_metric_cannot_borrow_another_requirement(self):
        for reason, query in (("缺少 IoU 实验", "method A F1 evaluation"),
                              ("缺少 F1 实验", "method A results")):
            with self.subTest(reason=reason):
                state, row, task = draft()
                state["query"] = "比较两种方法的 IoU，不要比较 F1。"
                task.update(user_requirement_quote="IoU", query=query, reason=reason)
                with patch(ROLE + ".json_call", new_callable=AsyncMock,
                           return_value=response(row, "insufficient", search_tasks=[task])):
                    await review_science(agent(), state)
                self.assertEqual(state["phase"], "revising")
                self.assertFalse(state["pending_search_queries"])
                self.assertEqual(state.get("review_search_round", 0), 0)

    async def test_analysis_and_review_reject_result_directed_queries_and_internal_ids(self):
        for candidate in ("A F1 improves 20％", "F1=0.82", "参考ev_internal", "dataset claim_private"):
            with self.subTest(query=candidate):
                state, row, task = draft()
                task["query"] = candidate
                gap = {"kind": "required_comparison", "description": "缺少 F1",
                       "user_requirement_quote": "F1", "search_queries": [candidate]}
                state["claims"] = []
                with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"critical_gaps": [gap]}):
                    await analyze_science(agent(), state)
                self.assertEqual(state["analysis_search_round"], 0)
                self.assertEqual(state["skipped_analysis_searches"][0]["reason"], "result_or_internal_id_in_query")
                state["claims"] = [row]
                with patch(ROLE + ".json_call", new_callable=AsyncMock,
                           return_value=response(row, "insufficient", search_tasks=[task])):
                    await review_science(agent(), state)
                self.assertEqual(state["phase"], "revising")
                self.assertFalse(state["pending_search_queries"])
                self.assertEqual(state["skipped_review_searches"][0]["reason"], "result_or_internal_id_in_query")

    async def test_analysis_checks_prior_requirements_and_keeps_complementary_queries(self):
        state, _, _ = draft()
        state.update(claims=[], query="比较 F1 和 IoU，不需要 Recall@20。")
        state["analysis_search_history"] = [{"query": "first search", "user_requirement_quote": " f1。"}]
        gaps = [{"kind": "required_comparison", "description": "缺少 " + metric, "section_id": "sec_1",
                 "user_requirement_quote": metric, "search_queries": queries}
                for metric, queries in (("F1", ["second search"]), ("IoU", ["IoU results", "IoU settings"]))]
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"critical_gaps": gaps}):
            await analyze_science(agent(), state)
        self.assertEqual(state["pending_search_queries"], ["IoU results", "IoU settings"])
        self.assertEqual(state["skipped_analysis_searches"][0]["reason"], "already_searched_requirement")
        self.assertEqual(state["evidence_assessment"]["topic_tasks"][0]["section_id"], "sec_1")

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


class BoundedRevisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_followup_reports_partial_application_in_completed_event_and_checkpoint(self):
        from router.research_router import ResumeResearchRequest, _prepare_bounded_recheck
        from test_runtime_improvements import fixture

        graph, _, calls = fixture(science=True)
        original, first, _ = draft("方法 A 取得领先。")
        second = claim(original, "方法 B 使用了卷积。", 1)
        add_papers(original, 2)
        for row in original["claims"]:
            row["verification_status"] = "supported"
        original.update(phase="completed", final_report="已归档的通过稿", iteration=3, max_iterations=3,
                        outcome="passed", research_outcome="passed", review_verdict="pass", quality_score=10)
        request = ResumeResearchRequest(additional_iterations=1, review_notes="请分别修改两段正文",
                                        review_claim_ids=[first["claim_id"], second["claim_id"]])
        state, _ = _prepare_bounded_recheck({"status": "completed", "state_json": original}, request)
        edits = [{"claim_id": first["claim_id"], "text": "方法 A 在该样本上得分较高。", "evidence_ids": first["evidence_ids"]},
                 {"claim_id": second["claim_id"], "text": second["claim_text"],
                  "evidence_ids": [original["papers"][1]["evidence_id"]]}]
        graph.writer.action = lambda saved: revise_science(agent(), saved)
        graph.critic.action = lambda saved: review_science(agent(), saved)

        async def reply(_, prompt, **kwargs):
            if kwargs.get("stage") == "revision":
                return {"revisions": edits}
            if "逐条审核下面科研段落" in prompt:
                return {"results": [review_result(c) for c in state["claims"]]}
            return {"critical_gaps": [], "search_tasks": []}

        with patch("service.deep_research_v2.graph.is_research_cancelled", return_value=False), \
                patch(ROLE + ".json_call", side_effect=reply):
            events = [event async for event in graph._run_simplified(state)]
        saved = graph.checkpoint_service.load_checkpoint()
        final = events[-1]
        self.assertEqual(calls, ["writer", "critic"])
        self.assertEqual(final["type"], "research_complete")
        self.assertEqual(final["outcome"], "completed_with_warnings")
        self.assertEqual(final["manual_review"], manual_review_summary(saved))
        self.assertEqual(final["manual_review"]["application_status"], "partial")
        self.assertEqual(final["claim_verification"]["supported"], 2)
        self.assertEqual(saved["review_history"][0]["state"], original)
        self.assertEqual(final["final_report"], saved["final_report"])
        self.assertIn("正文已修改 1/2 段，当前核验通过 2/2 段", final["final_report"])
        self.assertIn("仅更新出处", final["final_report"])
        self.assertNotIn(request.review_notes, json.dumps(final, ensure_ascii=False))

    async def test_omission_is_scoped_across_checkpoint_and_whole_report_is_rechecked(self):
        state, row, _ = draft()
        state["science_sections"].append({"id": "results", "title": "实验结果"})
        omission = {"section_id": "results", "user_requirement_quote": "F1"}
        with patch(ROLE + ".json_call", return_value=response(row, omitted_sections=[omission])):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "revising")
        self.assertIn("本节待补充", state["final_report"].split("## 实验结果")[1])
        state = json.loads(json.dumps(state))
        before = copy.deepcopy(state["claims"][0])
        addition = {"section_id": "results", "text": "方法 B 的 F1 已在原表中报告。", "evidence_ids": row["evidence_ids"]}
        invalid_edit = dict(addition, section_id="sec_1", claim_id=row["claim_id"])
        with patch(ROLE + ".json_call", return_value={"revisions": [invalid_edit], "additions": [
                dict(addition, section_id="sec_1", text="写错位置"), addition]}):
            await revise_science(agent(), state)
        self.assertEqual(len(state["claims"]), 2)
        self.assertEqual(state["claims"][0], before)
        new = state["claims"][1]
        self.assertEqual((new["section_id"], new["verification_status"]), ("results", "pending"))
        self.assertIsNone(state["quality_score"])
        self.assertEqual(state["phase"], "reviewing")
        decision = {"results": [review_result(c) for c in state["claims"]], "critical_gaps": [], "search_tasks": []}
        with patch(ROLE + ".json_call", return_value=decision) as reviewer:
            await review_science(agent(), state)
        reviewed = json.loads(reviewer.await_args_list[0].args[1].rsplit("\n段落：", 1)[1].split("\n证据：")[0])
        self.assertEqual([c["claim_id"] for c in reviewed], [before["claim_id"], new["claim_id"]])
        self.assertEqual(state["outcome"], "passed")
        self.assertFalse(state["review_addition_targets"])
        self.assertNotIn("本节待补充", state["final_report"])

    async def test_additions_are_checked_after_normalization_and_limited_to_first_six_candidates(self):
        state, row, _ = draft()
        row["verification_status"] = "supported"
        state["review_revision_requests"] = ["比较 F1"]
        eid = row["evidence_ids"][0]
        state["evidence_ledger"]["meta"] = {**state["evidence_ledger"][eid], "evidence_id": "meta", "evidence_level": "metadata"}
        item = {"section_id": "sec_1", "text": "新比较", "evidence_ids": [eid]}
        invalid = [dict(item, text=row["claim_text"] + " [1]"), dict(item, text="[1]"),
                   dict(item, text="第一段\n\n## 伪造章节"), dict(item, evidence_ids=["meta"]),
                   dict(item, evidence_links=[{"evidence_id": eid, "quote": "错误定位"}]),
                   dict(item, evidence_ids=[eid, "invented"])]
        with patch(ROLE + ".json_call", return_value={"additions": invalid + [item]}):
            await revise_science(agent(), state)
        self.assertEqual(state["claims"], [row])
        self.assertEqual(state["decision_trace"][-1]["outcome"], "unchanged")

    async def test_manual_partial_edit_protects_completed_targets_and_unverified_bystanders(self):
        state, first, _ = draft()
        second = claim(state, "第二段保持原文。", 1)
        third = claim(state, "核验服务失败，不能自动改写。", 2)
        add_papers(state, 2)
        first["verification_status"] = second["verification_status"] = "supported"
        third["verification_status"] = "unverified"
        manual = {"claim_ids": [first["claim_id"], second["claim_id"]], "notes": "请分别修改两段正文"}
        state["manual_review_request"] = initialize_manual_review(state, manual, new_request=True)
        with patch(ROLE + ".json_call", return_value={"revisions": [
                {"claim_id": first["claim_id"], "text": "已有条件限制。", "evidence_ids": first["evidence_ids"]},
                {"claim_id": second["claim_id"], "text": second["claim_text"],
                 "evidence_ids": [state["papers"][1]["evidence_id"]]}]}):
            await revise_science(agent(), state)
        self.assertEqual(manual["application_status"], "partial")
        self.assertIn("仅更新出处", state["final_report"])
        summary = manual_review_summary(state)
        self.assertTrue(summary["targets"][1]["citations_changed"])
        self.assertNotIn("baseline", json.dumps(summary))
        self.assertNotIn("notes", summary)
        first["verification_status"] = second["verification_status"] = "supported"
        frozen = copy.deepcopy([first, third])
        with patch(ROLE + ".json_call", return_value={"revisions": [
                {"claim_id": c["claim_id"], "text": f"改动 {i}", "evidence_ids": c["evidence_ids"]}
                for i, c in enumerate(state["claims"])]}):
            await revise_science(agent(), state)
        self.assertEqual([first, third], frozen)
        self.assertTrue(manual["applied"])
        self.assertEqual(manual["verification_status"], "unconfirmed")
        self.assertEqual(second["verification_status"], "pending")

    async def test_invalid_replacements_preserve_text_and_do_not_reuse_an_old_pass(self):
        state, row, _ = draft()
        row["verification_status"] = "supported"
        state.update(outcome="passed", research_outcome="passed", review_verdict="pass", quality_score=10)
        state["manual_review_request"] = initialize_manual_review(
            state, {"claim_ids": [row["claim_id"]], "notes": "请改正文"}, new_request=True)
        before = copy.deepcopy(row)
        edit = {"claim_id": row["claim_id"], "text": "新内容", "evidence_ids": row["evidence_ids"]}
        for edits in ([dict(edit, evidence_ids=["unknown"])], [edit, dict(edit, text="互相冲突的改法")],
                      [dict(edit, text="正文\n## 新章节")], [dict(edit, section_id="elsewhere")],
                      [dict(edit, text=row["claim_text"].replace("方法 A", "方 法A"))],
                      [dict(edit, text="  " + row["claim_text"] + "  ")]):
            with patch(ROLE + ".json_call", return_value={"revisions": edits}):
                await revise_science(agent(), state)
            self.assertEqual(row, before)
            self.assertIsNone(state["quality_score"])
            self.assertFalse(state["manual_review_request"]["revised_claim_ids"])
            self.assertEqual(state["decision_trace"][-1]["outcome"], "unchanged")
        with patch(ROLE + ".json_call", return_value=response(row)):
            await review_science(agent(), state)
        self.assertEqual(state["outcome"], "completed_with_warnings")
        self.assertGreater(state["unresolved_issues"], 0)

    async def test_conflict_batch_membership_does_not_reopen_the_same_dispute(self):
        state, a, _ = draft()
        b = claim(state, "方法 B 较低。", 1)
        c = claim(state, "方法 C 较低。", 2)
        for disputed, expected in (([a, b], [a, b]), ([a, c], [c])):
            results = [review_result(row, "contradicted" if row in disputed else "supported") for row in state["claims"]]
            with patch(ROLE + ".json_call", return_value={"results": results, "critical_gaps": [], "search_tasks": []}):
                await review_science(agent(), state)
            self.assertEqual(state["reanalysis_claim_ids"], sorted(row["claim_id"] for row in expected))
            state.pop("reanalysis_claim_ids")
        self.assertEqual(len(state["repair_analysis_history"]), 3)

    async def test_verification_retry_does_not_hide_a_noop_revision(self):
        state, row, _ = draft()
        row["verification_status"] = "insufficient"
        with patch(ROLE + ".json_call", return_value={"revisions": []}):
            await revise_science(agent(), state)
        with patch(ROLE + ".json_call", return_value={"results": [review_result(row, "insufficient")]}):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "review_retry")
        with patch(ROLE + ".json_call", return_value=response(row, "insufficient")):
            await review_science(agent(), state)
        self.assertEqual(state["stop_reason"], "no_progress")
        self.assertEqual(state["review_retry_count"], 1)
