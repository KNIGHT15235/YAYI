"""Offline invariants for evidence-grounded writing, revision and replay."""
import json
import unittest
from copy import deepcopy
from unittest.mock import AsyncMock, patch

from config.research_profiles import get_research_profile
from interview_scenario import HEADINGS, OVERREACH, QUERY, WRONG_LOCATION, replay
from table_case_study import page_rows, propose_rows
from service.deep_research_v2.citation_repair import (
    MAX_CHANGES, MAX_SUGGESTIONS, confirm_revisions, draft_identity, log_revisions, prepare_repairs,
    repair_kind, risk_signals, snapshot,
)
from service.deep_research_v2.evidence import (
    citation_numbers, comparison_rows, evidence_quote_candidates, normalize_paragraph, presented_links,
    register_evidence, research_sources, stable_id, validate_citations,
)
from service.deep_research_v2.literature_sources import publication_years
from service.deep_research_v2.research_brief import build_research_brief
from service.deep_research_v2.source_selection import allowed_sources, diversify
from service.deep_research_v2.science_revision import apply_revision
from service.deep_research_v2.science_roles import (
    assess_evidence, build_section_evidence_packets, corpus_analysis, evidence_input, outside_requested_years,
    plan_science, research_scope, review_science, write_science,
)
from service.deep_research_v2.writing_brief import fallback_sections, section_guidance, writing_brief
from test_science_engine import agent, fixture_state, paper, review_result

CALL = "service.deep_research_v2.science_roles.json_call"


def chunk(state, document, position, text, **kwargs):
    return register_evidence(state, {
        "title": "Paper " + document, "year": 2024, "document_id": document, "document_version": 1,
        "chunk_id": position, "knowledge_base_id": "example", "content": text, **kwargs,
    }, local=True)


class PlanTests(unittest.IsolatedAsyncioTestCase):
    def test_brief_and_language_variants(self):
        brief = writing_brief("请撰写《遥感综述》，约1200—1600字，最多3章：方法、实验、局限。")
        self.assertEqual(brief, {"title": "遥感综述", "chapters": 3, "target_chars": [1200, 1600],
                                 "headings": ["方法", "实验", "局限"]})
        self.assertIn("400–533", section_guidance(brief, 3, 0))
        self.assertEqual(writing_brief("分为两个章节，写2000字")["chapters"], 2)
        self.assertEqual(writing_brief("要求三章以内")["chapters"], 3)
        self.assertFalse(writing_brief("讨论第3章的内容"))
        for count in range(1, 9):
            self.assertEqual(len(fallback_sections({"chapters": count})), count)

    def test_publication_window_does_not_include_length(self):
        for size in ("约2000字", "1800—2000 字", "2000至2050个字"):
            question = "研究 2021-2025 年工作，正文" + size
            self.assertEqual(publication_years(question), [2021, 2025])
            scope = research_scope(question)
            self.assertEqual(scope["year_range"], [2021, 2025])
            self.assertFalse(outside_requested_years(question, scope))
            self.assertTrue(outside_requested_years("2019 年资料", scope))

    async def test_planning_heading_drift_falls_back_to_user_order(self):
        state = fixture_state()
        state["query"] = QUERY
        with patch(CALL, AsyncMock(return_value={"sections": [{"title": s} for s in reversed(HEADINGS)]})):
            await plan_science(agent(), state)
        self.assertEqual([s["title"] for s in state["outline"]], HEADINGS)
        self.assertEqual([t["section_id"] for t in state["research_tasks"]], ["sec_1", "sec_2", "sec_3"])
        self.assertTrue(all(t["verification_status"] == "unverified" for t in state["research_tasks"]))

    async def test_writer_cannot_cite_an_unseen_chapter_or_a_hidden_quote(self):
        state = fixture_state()
        state["query"] = "写一章，综述方法"
        shown = chunk(state, "a", "1", "提供的正文。" * 420 + "\n未展示的一行。")
        hidden = chunk(state, "b", "1", "另一篇文献。" * 24)
        eid = shown["evidence_id"]
        state["section_evidence_packets"] = {"sec_1": {"evidence_ids": [eid]}}
        tail = evidence_quote_candidates(shown)[-1]
        self.assertGreater(tail["text_span"]["end"], 2400)
        answer = {"paragraphs": [
            {"text": "跨章引用。", "evidence_ids": [hidden["evidence_id"]]},
            {"text": "试图偷用未提供的原文。", "evidence_ids": [eid],
             "evidence_links": [{"evidence_id": eid, "quote_id": tail["quote_id"]}]},
        ]}
        with patch(CALL, AsyncMock(return_value=answer)):
            await write_science(agent(), state)
        foreign, missing = state["claims"]
        self.assertFalse(foreign["evidence_ids"])
        self.assertEqual(foreign["evidence_link_errors"][0]["reason"], "source_outside_section")
        self.assertEqual(missing["evidence_link_errors"][0]["reason"], "location_outside_prompt")
        self.assertEqual(missing["citation_precision"], "chunk")
        self.assertTrue(state["citation_errors"])


class CorpusTests(unittest.TestCase):
    def test_fragment_deduplication_and_tags_use_distinct_units(self):
        state = fixture_state()
        state["research_profile"] = get_research_profile("remote_sensing")
        first = chunk(state, "one", "a", "孪生网络用于提取图像特征。" * 10, doi="10.1234/same")
        second = chunk(state, "one", "b", "Transformer 处理双时相输入。" * 10, doi="10.1234/same")
        register_evidence(state, paper(2, doi="10.1234/same"))
        register_evidence(state, paper(3, abstract="", evidence_level="metadata"))
        facts = assess_evidence(state)
        self.assertEqual(facts["required_evidence"]["content_bearing_sources"], 1)
        self.assertEqual(facts["required_evidence"]["content_fragments"], 3)
        self.assertEqual(corpus_analysis(state)["method_mentions"]["Transformer"], 1)
        state["retrieval_evidence_links"] = {first["evidence_id"]: {"section_ids": ["sec_1"]}}
        state["section_evidence_packets"] = {"sec_1": {"evidence_ids": [first["evidence_id"], second["evidence_id"]]}}
        state["claims"] = [normalize_paragraph(state, "方法说明", [second["evidence_id"]], "sec_1", 0)]
        state["manual_review_request"] = {"notes": "PRIVATE_NOTES_108"}
        view = build_research_brief(state)
        self.assertEqual([view[k] for k in ("sources", "fragments", "readable_sources", "cited_sources")], [2, 4, 1, 1])
        self.assertEqual([view["sections"][0][k] for k in ("retrieved", "sources", "cited")], [1, 1, 1])
        self.assertNotIn("PRIVATE_NOTES", json.dumps(view))

    def test_partial_doi_metadata_does_not_split_a_paper_or_consume_two_slots(self):
        state = fixture_state()
        a = chunk(state, "doc", "1", "long passage " * 30)
        b = chunk(state, "doc", "2", "short passage " * 7, doi="https://doi.org/10.1234/SHARED")
        web = register_evidence(state, paper(2, doi="10.1234/shared"))
        other = chunk(state, "other", "1", "other article " * 8)
        self.assertEqual(len(research_sources(state)), 2)
        numbers = citation_numbers(state)
        self.assertEqual(numbers[a["source_id"]], numbers[web["source_id"]])
        merged = next(p for p in state["papers"] if a["evidence_id"] in p["evidence_ids"])
        self.assertTrue(merged["doi"])
        self.assertIsNone(a["doi"])
        self.assertEqual(len(merged["evidence_ids"]), 3)
        ids = [row["evidence_id"] for row in (a, web, b, other)]
        self.assertEqual(diversify(ids, state["evidence_ledger"], 2), [ids[0], ids[-1]])

    def test_conflicting_dois_on_one_file_do_not_join_independent_publications(self):
        state = fixture_state()
        local = chunk(state, "one", "1", "local " * 22, doi="10.1234/a")
        chunk(state, "one", "2", "other " * 22, doi="10.1234/b")
        a = register_evidence(state, paper(1, doi="10.1234/a"))
        b = register_evidence(state, paper(2, doi="10.1234/b"))
        numbers = citation_numbers(state)
        self.assertEqual(len({numbers[row["source_id"]] for row in (local, a, b)}), 3)
        self.assertEqual(len(research_sources(state)), 3)

    def test_reused_chunk_numbers_do_not_replace_prior_versions_or_other_libraries(self):
        state = fixture_state()
        first = chunk(state, "doc", "1", "Original row with a longer excerpt. " * 6)
        quote = evidence_quote_candidates(first)[0]
        state["claims"] = [normalize_paragraph(state, "原始摘录。", [first["evidence_id"]], "sec_1", 0,
                                                [{"evidence_id": first["evidence_id"], "quote_id": quote["quote_id"]}])]
        second = chunk(state, "doc", "1", "New row.", document_version=2)
        other = chunk(state, "doc", "1", "Different library.", knowledge_base_id="other")
        repeated = chunk(state, "doc", "1", "New row.", document_version=2)
        self.assertEqual(second["evidence_id"], repeated["evidence_id"])
        self.assertEqual(len(state["evidence_ledger"]), 3)
        self.assertEqual(len(state["papers"]), 2)
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertNotEqual(other["source_id"], second["source_id"])
        self.assertEqual(second["content"], "New row.")
        self.assertFalse(validate_citations(state))

    def test_legacy_ids_survive_only_for_the_same_version(self):
        state = fixture_state()
        sid = stable_id("src_", "document:doc")
        eid = stable_id("ev_", sid + ":frag")
        state["evidence_ledger"][eid] = {"source_id": sid, "evidence_id": eid, "title": "Legacy",
                                          "knowledge_base_id": "example", "document_id": "doc",
                                          "document_version": 1, "chunk_id": "frag", "content": ""}
        same = chunk(state, "doc", "frag", "Old document")
        new = chunk(state, "doc", "frag", "New document", document_version=2)
        self.assertEqual(same["evidence_id"], eid)
        self.assertNotEqual(new["evidence_id"], eid)
        self.assertEqual(new["source_id"], sid)

    def test_diversity_before_truncation(self):
        ledger = {"a": {"source_id": "one"}, "b": {"source_id": "one"}, "c": {"source_id": "two"}}
        self.assertEqual(diversify(["a", "b", "b", "c"], ledger, 2), ["a", "c"])

    def test_missing_mapping_survives_shared_fallback(self):
        state = fixture_state()
        chunk(state, "a", "1", "shared evidence " * 10)
        state["analysis_section_matches"] = {"sec_1": {"coverage": "missing", "reason": "缺对照实验"}}
        pack = build_section_evidence_packets(state)["sec_1"]
        self.assertTrue(pack["evidence_ids"])
        self.assertEqual(pack["coverage"], "missing")
        self.assertEqual(pack["reason"], "缺对照实验")

    def test_partial_legacy_checkpoint_is_a_read_only_view(self):
        state = {"claims": [{"claim_id": "c"}], "revision_log": [{"example": True}]}
        view = build_research_brief(state)
        self.assertEqual(view["body_chars"], 0)
        view["revisions"].clear()
        self.assertTrue(state["revision_log"])

    def test_comparison_only_contains_existing_visible_quotes_from_same_material(self):
        state = fixture_state()
        a = chunk(state, "one", "a", "原文方法\n设定 A")
        b = chunk(state, "two", "b", "实验结果 B")
        materials = evidence_input(state)
        q1, q2 = (m["quote_candidates"][0]["quote_id"] for m in materials)
        hidden = {"quote_id": "img", "quote": "artificial", "asset_id": "illustration"}
        materials[0]["assets"] = [{"asset_id": "illustration", "type": "image", "hydration": {"status": "complete"}}]
        materials[0]["quote_candidates"].append(hidden)
        materials[1]["evidence_level"] = "metadata"
        rows = comparison_rows(materials, [
            {"evidence_id": a["evidence_id"], "method": q1, "result": q2, "limitation": "img",
             "setting": {"quote": "伪造"}, "excerpt": "篡改"},
            {"evidence_id": b["evidence_id"], "result": q2}, {"evidence_id": "absent", "method": q1},
            {"evidence_id": a["evidence_id"], "method": q1}, None,
        ])
        self.assertEqual(rows, [{"evidence_id": a["evidence_id"],
                                "cells": {"method": {"quote_id": q1, "excerpt": "原文方法",
                                                     "text_span": {"start": 0, "end": 4}, "document_version": 1,
                                                     "document_id": "one", "knowledge_base_id": "example", "chunk_id": "a"}}}])
        self.assertFalse(comparison_rows(materials, {}))

    def test_each_comparison_cell_keeps_its_own_document_and_version(self):
        state = fixture_state()
        chunk(state, "first", "a", "Method A", document_version=1, knowledge_base_id="kb-a")
        chunk(state, "second", "b", "Method B", document_version="v9", knowledge_base_id="kb-b")
        register_evidence(state, paper(1))
        materials = evidence_input(state)
        proposals = [{"evidence_id": m["evidence_id"], "method": m["quote_candidates"][0]["quote_id"]}
                     for m in reversed(materials)]
        rows = comparison_rows(materials, proposals)
        self.assertEqual(len(rows), 3)
        fields = ("document_id", "document_version", "chunk_id", "knowledge_base_id")
        for record in rows:
            cell = record["cells"]["method"]
            source = state["evidence_ledger"][record["evidence_id"]]
            self.assertEqual([cell.get(k) for k in fields], [source.get(k) for k in fields])
            self.assertIn(cell["excerpt"], source["content"])
        self.assertFalse(any(k in rows[0]["cells"]["method"] for k in fields))

    def test_truncated_repeats_do_not_prove_visibility_of_later_offsets(self):
        link = {"evidence_id": "a", "quote": "ABC", "text_span": {"start": 6, "end": 9}}
        self.assertFalse(presented_links([link], {"a": {"text": "ABC"}}))
        self.assertTrue(presented_links([link], {"a": {"text": "ABCDEFABC"}}))
        self.assertFalse(presented_links([{**link, "asset_id": "hidden"}], {"a": {"text": "ABCDEFABC"}}))


class SelectionTests(unittest.TestCase):
    def test_requested_representatives_are_an_upper_bound_not_a_minimum(self):
        question = "最多3章，选取最多3篇有真实证据的代表论文。"
        self.assertEqual(writing_brief(question)["representative_limit"], 3)
        self.assertEqual(writing_brief("至多两篇核心文献")["representative_limit"], 2)
        self.assertNotIn("representative_limit", writing_brief("每章最多3篇论文"))
        state = fixture_state(60)
        state["query"] = question
        register_evidence(state, paper(1))
        self.assertTrue(assess_evidence(state)["sufficient"])

    def test_representative_sources_cover_chapters_within_one_global_cap(self):
        state = fixture_state()
        state.update(query="选取最多两篇代表性论文", outline=[{"id": "s1"}, {"id": "s2"}])
        ids = [chunk(state, doc, str(i), "直接相关的方法与研究结论。" * 12)["evidence_id"]
               for i, doc in enumerate(("a", "a", "b", "c"))]
        state["analysis_section_matches"] = {
            "s1": {"coverage": "sufficient", "evidence_ids": ids[:3]},
            "s2": {"coverage": "sufficient", "evidence_ids": ids[3:]},
        }
        packets = build_section_evidence_packets(state)
        self.assertEqual(len(state["writing_selection"]), 2)
        self.assertEqual(allowed_sources(state), {ids[0], ids[1], ids[3]})
        self.assertEqual(packets["s1"]["coverage"], "partial")
        self.assertEqual(packets["s2"]["evidence_ids"], ids[3:])
        self.assertEqual(len(state["evidence_ledger"]), 4)
        problem = {"claim_id": "a", "section_id": "s1", "claim_text": "研究结论。", "evidence_ids": [ids[2]]}
        materials, _ = prepare_repairs(state, [problem], evidence_input)
        self.assertEqual({item["evidence_id"] for item in materials}, allowed_sources(state))

    def test_preserve_supported_sources_and_flag_displaced_chapter(self):
        state = fixture_state()
        state["query"] = "选取最多1篇论文"
        a, b = [register_evidence(state, paper(i))["evidence_id"] for i in (1, 2)]
        state["analysis_section_matches"] = {"sec_1": {"coverage": "sufficient", "evidence_ids": [a]}}
        state["claims"] = [{"claim_id": "c", "evidence_ids": [b], "verification_status": "supported"}]
        packets = build_section_evidence_packets(state)
        self.assertEqual(allowed_sources(state), {b})
        self.assertEqual(packets["sec_1"]["coverage"], "missing")
        self.assertTrue(build_research_brief(state)["selection"][0]["pinned"])


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.state = fixture_state()
        evidence = chunk(self.state, "study", "p1", (
            "基线方法在测试集 X 上的准确率为 80%。\n"
            "新方法在测试集 X 上的准确率为 84%。\n"
            "只使用固定的光学影像划分。该实验仅覆盖甲地区，迁移仍待验证。"
        ))
        self.eid = evidence["evidence_id"]
        self.old, self.new, _ = [c["quote_id"] for c in evidence_quote_candidates(evidence)]
        self.claim = normalize_paragraph(self.state, WRONG_LOCATION, [self.eid], "sec_1", 0,
                                         [{"evidence_id": self.eid, "quote_id": self.old}])
        self.claim.update(verification_status="insufficient", reason="wrong row", review_details={
            "location_checks": [{"location_id": "L1", "evidence_id": self.eid, "relation": "insufficient"}]})
        self.state["claims"] = [self.claim]
        self.cid = self.claim["claim_id"]
        self.edit = {"claim_id": self.cid, "text": WRONG_LOCATION, "evidence_ids": [self.eid],
                     "evidence_links": [{"evidence_id": self.eid, "quote_id": self.new}]}

    def test_candidates_never_edit_or_approve_the_draft(self):
        before = deepcopy(self.claim)
        decoy = register_evidence(self.state, paper(5, abstract=WRONG_LOCATION, evidence_level="metadata"))
        _, [item] = prepare_repairs(self.state, [self.claim], evidence_input)
        self.assertEqual(item["action"], "relocate")
        self.assertEqual(item["candidates"], [{"quote_id": self.new, "evidence_id": self.eid, "origin": "same_evidence"}])
        self.assertNotIn(decoy["evidence_id"], json.dumps(item))
        self.assertEqual(self.claim, before)
        self.assertEqual(item["signals"], ["number", "location"])

    def test_candidate_budget_counts_repeated_ids_across_claims(self):
        problems = [{**self.claim, "claim_id": str(i)} for i in range(MAX_SUGGESTIONS + 3)]
        _, items = prepare_repairs(self.state, problems, evidence_input)
        self.assertEqual(sum(len(item["candidates"]) for item in items), MAX_SUGGESTIONS)
        self.assertEqual(len(items), len(problems))

    def test_unoffered_quote_cannot_be_proposed_or_committed(self):
        def small_prompt(state, ids, **_):
            return evidence_input(state, ids, limit=22)
        materials, [item] = prepare_repairs(self.state, [self.claim], small_prompt)
        self.assertEqual(item["candidates"], [])
        rejected = {}
        self.assertFalse(apply_revision(self.state, {"revisions": [self.edit]}, [self.claim], materials, rejected=rejected))
        self.assertEqual(rejected[self.cid], "invalid_edit")
        self.assertEqual(self.claim["verification_status"], "insufficient")

    def test_number_alone_is_not_a_search_key(self):
        _, [item] = prepare_repairs(self.state, [{**self.claim, "claim_text": "84%"}], evidence_input)
        self.assertFalse(item["candidates"])
        self.assertNotIn("number", risk_signals({"claim_text": "只比较 F1 与 IoU。"}))

    def test_route_is_not_a_verdict(self):
        for status, kind in [("unverified", "retry"), ("pending", "retry"), ("supported", "manual"),
                             ("contradicted", "conflict")]:
            self.assertEqual(repair_kind({**self.claim, "verification_status": status}), kind)
        self.assertEqual(repair_kind({**self.claim, "claim_text": OVERREACH, "review_details": {
            "assertion_checks": [{"relation": "insufficient"}]}}), "narrow")

    def test_failed_location_cannot_be_dropped_even_with_a_second_valid_pointer(self):
        other = chunk(self.state, "b", "c", "另一个实验只提供背景资料。" * 8)
        oid = other["evidence_id"]
        for ids, links in [
            ([self.eid], []),
            ([self.eid, oid], [{"evidence_id": oid, "quote_id": evidence_quote_candidates(other)[0]["quote_id"]}]),
        ]:
            rejected = {}
            edit = {**self.edit, "evidence_ids": ids, "evidence_links": links}
            accepted = apply_revision(self.state, {"revisions": [edit]}, [self.claim], evidence_input(self.state),
                                      rejected=rejected)
            self.assertFalse(accepted)
            self.assertEqual(rejected[self.cid], "lost_location")

    def test_no_op_and_oscillating_revision_are_rejected(self):
        old = deepcopy(self.edit)
        old["evidence_links"][0]["quote_id"] = self.old
        before = {self.cid: snapshot(self.claim)}
        rejected = {}
        materials, items = prepare_repairs(self.state, [self.claim], evidence_input)
        self.assertFalse(apply_revision(self.state, {"revisions": [old]}, [self.claim], materials, rejected=rejected))
        self.assertEqual(rejected[self.cid], "unchanged")
        accepted = apply_revision(self.state, {"revisions": [self.edit]}, [self.claim], materials)
        self.assertEqual(accepted, {self.cid})
        self.assertEqual(self.claim["verification_status"], "pending")
        log_revisions(self.state, before, items, accepted, set(), {})
        self.assertEqual(self.state["revision_log"][0]["change"], "citation")
        self.assertFalse(apply_revision(self.state, {"revisions": [old]}, [self.claim], materials, rejected=rejected))
        self.assertEqual(rejected[self.cid], "repeated_draft")

    def test_recheck_binds_text_and_exact_locations(self):
        before = snapshot(self.claim)
        event = {"claim_id": self.cid, "recheck": "pending", "after": before}
        self.state["revision_log"] = [event]
        self.claim["evidence_links"][0]["document_version"] = 2
        self.claim["verification_status"] = "supported"
        confirm_revisions(self.state)
        self.assertNotEqual(draft_identity(self.claim), before["identity"])
        self.assertEqual(event["recheck"], "superseded")
        self.assertEqual(event["after"]["sources"][0]["version"], 1)

    def test_audit_history_bound(self):
        for _ in range(MAX_CHANGES + 3):
            log_revisions(self.state, {self.cid: snapshot(self.claim)}, [], set(), set(), {self.cid: "unchanged"})
        self.assertEqual(len(self.state["revision_log"]), MAX_CHANGES)
        self.assertEqual(self.state["omitted_revision_count"], 3)


class ReviewRetryTests(unittest.IsolatedAsyncioTestCase):
    async def interrupted(self, *, coverage_only=False):
        state = fixture_state()
        state.update(phase="reviewing", search_web=False, search_local=True)
        entry = chunk(state, "one", "a", "孪生网络用于提取图像特征。" * 10)
        state["claims"] = [normalize_paragraph(state, text, [entry["evidence_id"]], "sec_1", i)
                           for i, text in enumerate(("图像特征得到改善。", "网络提取图像特征。", "作者给出计算方法。"))]
        a, b, c = state["claims"]
        results = [review_result(a, "insufficient"), review_result(b)]
        replies = ([{"results": results + [review_result(c)]}, {}] if coverage_only else
                   [{"results": results}, {"results": []}, {"critical_gaps": [], "search_tasks": []}])
        with patch(CALL, AsyncMock(side_effect=replies)):
            await review_science(agent(), state)
        self.assertEqual(state["phase"], "review_retry")
        self.assertEqual(state["claims"][0]["verification_status"], "insufficient")
        return json.loads(json.dumps(state, ensure_ascii=False))

    async def test_same_draft_retry_preserves_positive_and_negative_after_resume(self):
        state = await self.interrupted()
        a, b, c = state["claims"]
        with patch(CALL, AsyncMock(side_effect=[{"results": [review_result(c)]},
                                               {"critical_gaps": [], "search_tasks": []}])) as model:
            await review_science(agent(), state)
        self.assertEqual(model.await_count, 2)
        prompt = model.await_args_list[0].args[1]
        self.assertNotIn(a["claim_id"], prompt)
        self.assertNotIn(b["claim_id"], prompt)
        self.assertIn(c["claim_id"], prompt)
        self.assertEqual([x["status"] for x in state["claim_verification"]["results"]],
                         ["insufficient", "supported", "supported"])
        self.assertEqual(state["review_contract_audit"][-1]["retained_claim_ids"], [a["claim_id"], b["claim_id"]])
        self.assertNotEqual(state["review_verdict"], "pass")
        self.assertNotIn("review_retry_fingerprint", state)

    async def test_coverage_only_retry_does_not_revote_completed_claims(self):
        state = await self.interrupted(coverage_only=True)
        with patch(CALL, AsyncMock(return_value={"critical_gaps": [], "search_tasks": []})) as model:
            await review_science(agent(), state)
        self.assertEqual(model.await_count, 1)
        self.assertTrue(model.await_args.args[1].startswith("执行 Review"))
        self.assertEqual(state["claim_verification"]["insufficient"], 1)
        self.assertFalse(state["review_contract_audit"][-1]["attempts"])

    async def test_changed_draft_evidence_or_results_invalidates_retry(self):
        checkpoint = await self.interrupted()
        for change in ("claim", "material", "verdict", "phase", "legacy"):
            with self.subTest(change=change):
                state = deepcopy(checkpoint)
                if change == "claim":
                    state["claims"][-1]["claim_text"] = "本段经过修改。"
                elif change == "material":
                    next(iter(state["evidence_ledger"].values()))["content"] += "其他实验。"
                elif change == "verdict":
                    state["claim_verification"]["results"][0]["status"] = "supported"
                elif change == "phase":
                    state["phase"] = "reviewing"
                else:
                    del state["review_retry_fingerprint"]
                with patch(CALL, AsyncMock(side_effect=[{"results": [review_result(c) for c in state["claims"]]},
                                                       {"critical_gaps": [], "search_tasks": []}])) as model:
                    await review_science(agent(), state)
                for claim in state["claims"]:
                    self.assertIn(claim["claim_id"], model.await_args_list[0].args[1])
                self.assertFalse(state["review_contract_audit"][-1]["retained_claim_ids"])


class TableExerciseTests(unittest.TestCase):
    spec = {"table": "I", "file": "sample.pdf", "headers": ["Method P R F1"],
            "row_names": ["Base", "Alpha"], "width": 3, "field_indices": [0, 1, 2]}
    text = "Introduction\nTABLE I\nMethod P R F1\nBase 0.8 0.8 0.8\nAlpha 0.7 0.5 0.6\nTABLE II\nAlpha 0.3 0.4 0.5"

    def test_highlight_exact_cell_even_when_values_repeat(self):
        row = page_rows(self.spec, self.text)[0]
        cell = row["cells"][2]
        self.assertGreater(cell["start"], row["cells"][1]["start"])
        start, end = (row["offset"] + cell[key] for key in ("start", "end"))
        self.assertEqual(self.text[start:end], "0.8")
        self.assertEqual(self.text[end], "\n")

    def test_changed_table_layout_is_never_silently_mapped(self):
        for bad in [self.text.replace("P R F1", "F1 R P"), self.text.replace("Base 0.8", "Base"),
                    self.text.replace("TABLE II", "TABLE I"), self.text.replace("Alpha 0.7", "Beta 0.7")]:
            with self.assertRaises(ValueError):
                page_rows(self.spec, bad)

    def test_real_repair_function_gets_only_the_injected_bad_pointer(self):
        state = fixture_state()
        rows = page_rows(self.spec, self.text)
        source = [chunk(state, "source", str(i), row["excerpt"]) for i, row in enumerate(rows)]
        eid = source[0]["evidence_id"]
        claim = normalize_paragraph(state, "Alpha test F1 0.8", [eid], "s", 0, [{"evidence_id": eid, "quote": "0.8"}])
        claim.update(verification_status="insufficient", review_details={
            "location_checks": [{"evidence_id": eid, "relation": "insufficient"}]})
        self.assertEqual(propose_rows(state, rows, [claim]), {"action": "relocate", "rows": ["Alpha"]})
        self.assertEqual(claim["verification_status"], "insufficient")


class ReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_repair_changes_one_pointer_and_one_overreach_then_reviews_all(self):
        report = await replay("repaired")
        self.assertEqual(report["outcome"], "passed")
        self.assertEqual([(r["supported"], r["total"]) for r in report["reviews"]], [(4, 6), (6, 6)])
        view = report["research_brief"]
        first, second = view["revisions"]
        self.assertEqual([s["title"] for s in view["sections"]], HEADINGS)
        self.assertEqual(view["analysis_searches"], 1)
        self.assertEqual((first["action"], first["change"]), ("relocate", "citation"))
        self.assertEqual(first["before"]["text"], first["after"]["text"])
        self.assertIn("80%", first["before"]["sources"][0]["excerpt"])
        self.assertIn("84%", first["after"]["sources"][0]["excerpt"])
        chosen = first["after"]["sources"][0]
        candidates = {c["quote_id"]: c for c in first["candidates"]}
        self.assertEqual(candidates[chosen["quote_id"]]["excerpt"], chosen["excerpt"])
        self.assertNotIn(first["before"]["sources"][0]["quote_id"], candidates)
        self.assertEqual((second["action"], second["change"]), ("narrow", "text"))
        self.assertTrue(all(item["recheck"] == "supported" for item in view["revisions"]))
        self.assertNotIn(OVERREACH, report["final_report"])
        self.assertIn("已引材料的原文对照", report["final_report"])
        self.assertIn("新方法｜测试集 X", report["final_report"])
        self.assertEqual([s["cited"] for s in view["sections"]], [2, 1, 1])
        for claim in report["claims"]:
            self.assertEqual(claim["verification_status"], "supported")
            self.assertGreater(len(claim["review_details"]["location_checks"]), 0)

    async def test_supported_claims_do_not_imply_complete_task(self):
        report = await replay("gap")
        self.assertEqual(report["reviews"][-1]["supported"], 6)
        self.assertEqual(report["outcome"], "completed_with_warnings")
        self.assertEqual(report["review_verdict"], "needs_revision")
        self.assertTrue(report["research_brief"]["gaps"])
        self.assertEqual(report["research_brief"]["sources"], 2)
        self.assertNotEqual(report["research_brief"]["sections"][-1]["coverage"], "sufficient")

    async def test_no_remaining_rewrites_does_not_consume_technical_retry(self):
        report = await replay("unavailable", max_iterations=0)
        self.assertEqual(report["stop_reason"], "review_unavailable")
        self.assertEqual([r["unverified"] for r in report["reviews"]], [6, 6])
        self.assertNotIn("revising", report["phases"])

    async def test_unavailable_review_never_fabricates_a_repair(self):
        report = await replay("unavailable")
        self.assertEqual(report["stop_reason"], "review_unavailable")
        self.assertEqual(report["review_verdict"], "unconfirmed")
        self.assertEqual([r["checked"] for r in report["reviews"]], [0, 0])
        self.assertFalse(report["research_brief"]["revisions"])
        self.assertTrue(all(c["verification_status"] == "unverified" for c in report["claims"]))
