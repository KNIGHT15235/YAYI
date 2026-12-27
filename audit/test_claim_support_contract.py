"""Synthetic reviewer outputs verify coverage and routing, not model accuracy."""
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

from test_science_engine import agent, fixture_state, paper
from service.deep_research_v2.evidence import (
    evidence_quote_candidates, normalize_paragraph, register_evidence, validate_citations,
)
from service.deep_research_v2.review_quality import (
    assertion_units, build_review_claim, build_review_materials, validate_review_response,
)
from service.deep_research_v2.science_roles import evidence_input, review_science, revise_science

ROLE = "service.deep_research_v2.science_roles"
RESULTS = "Experiment A: F1=82.\nExperiment B: F1=90.\n" + "Same evaluation split. " * 4


def result(claim, evidence, assertions, locations=()):
    return {"claim_id": claim["claim_id"], "status": "supported", "reason": "Synthetic verdict",
            "reason_code": "content_checked",
            "evidence_checks": [{"evidence_id": eid, "relation": "supports", "reason": "Source contains result"}
                                for eid in evidence],
            "location_checks": [{"location_id": lid, "relation": relation, "reason": reason}
                                for lid, relation, reason in locations],
            "assertion_checks": [{"assertion_id": aid, "relation": relation, "reason": "Specific fixture result",
                                  "evidence_ids": eids, "location_ids": lids}
                                 for aid, relation, eids, lids in assertions]}


class ClaimSupportTests(unittest.TestCase):
    def setUp(self):
        self.state = fixture_state(1)
        self.first = register_evidence(self.state, paper(1, abstract=RESULTS))["evidence_id"]
        self.second = register_evidence(self.state, paper(2))["evidence_id"]
        self.materials = build_review_materials(evidence_input(self.state, [self.first, self.second]))
        self.both = [self.first, self.second]
        self.claim = normalize_paragraph(self.state, "A 的 F1 为 82，第二篇使用卷积网络。", self.both, "sec_1", 0)
        self.answer = result(self.claim, self.both, [
            ("A1", "supports", [self.first], []), ("A2", "supports", [self.second], [])])

    def validate(self, claim, answer):
        return validate_review_response({"results": [answer]}, [claim], self.materials)

    def test_compound_support_can_come_from_complementary_sources(self):
        accepted, errors = self.validate(self.claim, self.answer)
        self.assertFalse(errors)
        self.assertEqual(accepted[0]["status"], "supported")
        self.assertEqual([a["text"] for a in accepted[0]["assertion_checks"]], ["A 的 F1 为 82", "第二篇使用卷积网络"])
        self.assertEqual(accepted[0]["assertion_checks"][1]["evidence_ids"], [self.second])

    def test_joint_support_for_one_conclusion(self):
        claim = normalize_paragraph(self.state, "两篇论文都报告了实验。", self.both, "sec_1", 0)
        row = result(claim, self.both, [("A1", "supports", self.both, [])])
        accepted, errors = self.validate(claim, row)
        self.assertFalse(errors)
        self.assertEqual(accepted[0]["status"], "supported")

    def test_does_not_treat_decimal_or_thousands_separators_as_sentences(self):
        units = assertion_units("A 为 1,000.50 且优于 B；代价未知。")
        self.assertEqual([u["text"] for u in units], ["A 为 1,000.50", "且优于 B", "代价未知"])

    def test_single_unsupported_subclaim_overrules_optimistic_summary(self):
        self.answer["assertion_checks"][1].update(relation="insufficient", reason="No statement about architecture")
        accepted, errors = self.validate(self.claim, self.answer)
        self.assertFalse(errors)
        self.assertEqual(accepted[0]["status"], "insufficient")
        self.assertIn("No statement about architecture", accepted[0]["reason"])

    def test_irrelevant_second_citation_cannot_hide_behind_first(self):
        claim = normalize_paragraph(self.state, "A 的 F1 为 82。", self.both, "sec_1", 0)
        row = result(claim, self.both, [("A1", "supports", [self.first], [])])
        for relation in ("insufficient", "supports"):
            # Even an apparently supportive reference must be used somewhere.
            row["evidence_checks"][1].update(relation=relation, reason="Not used by any assertion")
            accepted, errors = self.validate(claim, row)
            self.assertFalse(errors)
            self.assertEqual(accepted[0]["status"], "insufficient")

    def test_missing_duplicate_foreign_and_malformed_ids_are_retried(self):
        original = self.answer["assertion_checks"]
        for rows in [None, [], original[:-1], original + [original[0]], original + [{}],
                     [original[0], {**original[1], "assertion_id": ["A2"]}],
                     [original[0], {**original[1], "evidence_ids": ["wrong"]}],
                     [original[0], {**original[1], "location_ids": [["L1"]]}],
                     [original[0], {**original[1], "evidence_ids": []}]]:
            with self.subTest(rows=rows):
                accepted, errors = self.validate(self.claim, {**self.answer, "assertion_checks": rows})
                self.assertIn(self.claim["claim_id"], errors)
                self.assertFalse(accepted)

    def test_precise_quote_not_optional_or_transferable(self):
        claim = normalize_paragraph(self.state, self.claim["claim_text"], self.both, "sec_1", 0,
                                    [{"evidence_id": self.first, "quote": "Experiment A: F1=82."}])
        answer = result(claim, self.both, [
            ("A1", "supports", [self.first], ["L1"]), ("A2", "supports", [self.second], [])],
            [("L1", "supports", "Right experimental result")])
        accepted, errors = self.validate(claim, answer)
        self.assertFalse(errors)
        self.assertEqual(accepted[0]["location_checks"][0]["excerpt"], "Experiment A: F1=82.")
        forged = copy.deepcopy(answer)
        forged["location_checks"][0]["quote"] = "Experiment B: F1=90."
        accepted, errors = self.validate(claim, forged)
        self.assertFalse(accepted)
        self.assertIn("location_quote_outside_selection", errors[claim["claim_id"]])
        for replacement in [[], answer["location_checks"] * 2,
                            [{**answer["location_checks"][0], "location_id": "L99"}]]:
            accepted, errors = self.validate(claim, {**answer, "location_checks": replacement})
            self.assertFalse(accepted)
            self.assertIn(claim["claim_id"], errors)
        for ids in [[], ["L1"]]:
            invalid = copy.deepcopy(answer)
            invalid["assertion_checks"][0]["location_ids"] = []
            invalid["assertion_checks"][1]["location_ids"] = ids
            accepted, errors = self.validate(claim, invalid)
            self.assertIn("assertion_without_selected_location", errors[claim["claim_id"]])
            if ids:
                self.assertIn("location_evidence_mismatch", errors[claim["claim_id"]])

    def test_row_without_quote_uses_exact_authorized_row(self):
        table = {"document_id": "doc1", "document_version": "v1", "asset_id": "table_1",
                 "type": "table", "content": "A | 82\nB | 90", "hydration": {"status": "partial"},
                 "locator": {"table_rows": [{"row_index": 1, "cells": ["A", "82"]},
                                            {"row_index": 2, "cells": ["B", "90"]}]}}
        row = register_evidence(self.state, paper(7, document_id="doc1", chunk_id="c1", document_version="v1",
                                                  assets=[table]), local=True)
        eid = row["evidence_id"]
        claim = normalize_paragraph(self.state, "A 的 F1 为 82。", [eid], "sec_1", 0,
                                    [{"evidence_id": eid, "asset_id": "table_1", "locator": {"row_index": 2},
                                      "selected_row_text": "A | 82"}])
        self.state["claims"] = [claim]
        self.assertFalse(validate_citations(self.state))
        self.materials = build_review_materials(evidence_input(self.state, [eid]))
        location = build_review_claim(claim, self.materials)["locations"][0]
        self.assertEqual(location["excerpt"], "B | 90")
        self.assertEqual(location["locator"]["row_index"], 2)
        self.assertTrue(location["readable"])
        self.materials = build_review_materials(evidence_input(self.state, [eid], max_content_chars=100))
        hidden = build_review_claim(claim, self.materials)["locations"][0]
        self.assertFalse(hidden["readable"])
        self.assertNotIn("excerpt", hidden)
        wrong = result(claim, [eid], [("A1", "supports", [eid], ["L1"])], [("L1", "supports", "guessed")])
        _, errors = self.validate(claim, wrong)
        self.assertIn("unreadable_location_used", errors[claim["claim_id"]])


class ClaimReviewFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_line_downgrades_without_semantic_retry_and_repair_clears_prior_checks(self):
        state = fixture_state(1)
        evidence = register_evidence(state, paper(3, abstract=RESULTS))
        eid = evidence["evidence_id"]
        first, second = evidence_quote_candidates(evidence)[:2]
        claim = normalize_paragraph(state, "A 的 F1 为 82。", [eid], "sec_1", 0,
                                    [{"evidence_id": eid, "quote_id": second["quote_id"]}])
        state.update(claims=[claim], science_sections=[{"id": "sec_1", "title": "结果"}], iteration=0, max_iterations=1)
        self.assertEqual(validate_citations(state), [])  # a real line in the right document
        response = result(claim, [eid], [("A1", "supports", [eid], ["L1"])],
                          [("L1", "insufficient", "选中的是 B，正文讨论 A")])
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"results": [response]}) as model, \
             patch(ROLE + ".review_search_tasks", new_callable=AsyncMock, return_value=[]):
            await review_science(agent(), state)
        self.assertEqual(model.await_count, 1)
        prompt = model.await_args.args[1]
        payload = json.loads(prompt.rsplit("\n段落：", 1)[1].split("\n证据：", 1)[0])[0]
        self.assertEqual(payload["locations"][0]["excerpt"], "Experiment B: F1=90.")
        self.assertEqual(payload["locations"][0]["text_span"], second["text_span"])
        self.assertEqual(claim["verification_status"], "insufficient")
        self.assertEqual(claim["review_details"]["location_checks"][0]["relation"], "insufficient")
        self.assertNotEqual(state["review_verdict"], "pass")
        self.assertIn("请核对第 1 处引用", state["final_report"])
        self.assertIn("选中的是 B", state["final_report"])
        previous = copy.deepcopy(state["claim_verification"])
        state["review_history"] = [{"state": {"claim_verification": state["claim_verification"]}}]
        edit = {"claim_id": claim["claim_id"], "text": claim["claim_text"], "evidence_ids": [eid],
                "evidence_links": [{"evidence_id": eid, "quote_id": first["quote_id"]}]}
        with patch(ROLE + ".json_call", new_callable=AsyncMock, return_value={"revisions": [edit]}):
            await revise_science(agent(), state)
        self.assertEqual(claim["verification_status"], "pending")
        self.assertNotIn("review_details", claim)
        self.assertEqual(state["claim_verification"]["results"], [])
        self.assertEqual(state["claim_verification"]["pending"], 1)
        self.assertEqual(state["claim_verification"]["coverage"], 0)
        self.assertIsNone(state["quality_score"])
        self.assertEqual(state["review_history"][0]["state"]["claim_verification"], previous)
        self.assertNotIn("选中的是 B", state["final_report"])
        self.assertIn("待核验", state["final_report"])
