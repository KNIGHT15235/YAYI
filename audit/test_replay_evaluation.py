"""No service imports. These tests check the scorer, not the underlying research model."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .replay_evaluation import blind_record, compare, evaluate, main, read_rows, replay_record
    from .replay_example import example_files
else:
    from replay_evaluation import blind_record, compare, evaluate, main, read_rows, replay_record
    from replay_example import example_files


def single(**targets):
    return {"q": dict(id="q", question="Which document?", **targets)}


class ReplayTests(unittest.TestCase):
    def test_blind_record_isolated_from_runtime_verdict_and_superseded_draft(self):
        state = {"_user_id": "private_user", "claims": [{"claim_id": "c", "claim_text": "A scored 82.",
                 "verification_status": "supported", "reason": "private_judgment", "evidence_ids": ["e"],
                 "evidence_links": [{"evidence_id": "e", "quote": "82", "verification": "validated"}]}],
                 "decision_trace": [{"node": "review", "outcome": "pass", "iteration": 0}],
                 "evidence_ledger": {"e": {"content": "A: 82", "url": "private_url"},
                                     "unused": {"content": "private_other"}}}
        blind = blind_record("q", state)
        self.assertNotIn("private", json.dumps(blind))
        self.assertNotIn("supported", json.dumps(blind))
        self.assertNotIn("trace", blind)
        notes = {"c": {**blind["claims"][0], "human": "unsupported", "judge": "supported"}}
        row = replay_record("q", state, notes)
        self.assertNotIn("ranked_docs", row)
        self.assertEqual(row["trace"], [{"node": "review", "outcome": "pass"}])
        self.assertEqual(row["claims"][0]["human"], "unsupported")
        state["claims"][0]["evidence_links"][0]["quote"] = "A: 82"
        with self.assertRaisesRegex(ValueError, "different references"):
            replay_record("q", state, notes)
        state["claims"][0]["claim_text"] = "New text."
        with self.assertRaisesRegex(ValueError, "another draft"):
            replay_record("q", state, notes)

    def test_deduplicate_before_cutoff_and_macro_average(self):
        cases = single(relevant_docs=["20", "20", "21"])
        cases["other"] = {"id": "other", "question": "other?", "relevant_docs": ["x"]}
        rank = ["1"] * 21 + [str(i) for i in range(2, 22)]
        runs = {"other": {"ranked_docs": ["x"]},
                "q": {"ranked_docs": rank, "strategies": {"dense": rank}}}
        result = evaluate(cases, runs)
        self.assertEqual(result["retrieval"]["recall_at_20"], .75)
        self.assertEqual(result["details"][0]["retrieval"]["missing_docs"], ["21"])
        self.assertEqual(result["retrieval"]["strategies"]["dense"],
                         {"questions": 1, "recall_at_20": None})
        self.assertIsNone(result["quality"]["support_rate"])
        self.assertIsNone(result["trajectory"]["match_rate"])

    def test_judge_never_supplies_missing_gold_or_unverified_answer_points(self):
        cases = single(required_points=["p", "q"])
        run = {"q": {"claims": [
            {"id": "a", "points": ["p"], "judge": "supported"},
            {"id": "b", "points": ["q"], "human": "uncertain", "judge": "supported"},
            {"id": "c", "points": ["q"], "human": "unsupported", "judge": "unsupported"},
        ]}}
        result = evaluate(cases, run)
        self.assertEqual(result["quality"]["unlabeled"], 1)
        self.assertEqual(result["quality"]["support_rate"], 0)
        self.assertEqual(result["quality"]["required_coverage"], 0)
        self.assertEqual(result["judge_check"]["paired"], 2)
        self.assertEqual(result["judge_check"]["agreement"], .5)
        self.assertEqual(result["judge_check"]["by_human_then_judge"]["uncertain"]["supported"], 1)
        self.assertEqual(compare(result, result)["status"], "blocked")

    def test_deleting_content_cannot_pass_even_if_support_rate_increases(self):
        cases = single(required_points=["a", "b"])
        good = {"id": "ok", "human": "supported", "points": ["a", "a"]}
        before = evaluate(cases, {"q": {"claims": [good, {"id": "no", "human": "unsupported"}]}})
        after = evaluate(cases, {"q": {"claims": [dict(good, points=["b"])]}})
        delta = compare(after, before)
        self.assertGreater(delta["delta"]["support_rate"], 0)
        self.assertEqual(delta["delta"]["required_coverage"], 0)
        self.assertEqual(delta["lost_required_points"], {"q": ["a"]})
        self.assertEqual(delta["status"], "regressed")
        deleted = evaluate(cases, {"q": {"claims": []}})
        self.assertEqual(deleted["quality"]["support_rate"], 0)
        self.assertEqual(deleted["quality"]["required_coverage"], 0)
        self.assertIsNone(deleted["judge_check"]["agreement"])
        self.assertEqual(compare(deleted, before)["status"], "regressed")

    def test_trace_checks_repeat_order_outcome_and_missing_or_extra_steps(self):
        get = {"node": "retrieval", "outcome": "initial", "iteration": 0}
        analyze = {"node": "analysis", "outcome": "retrieve"}
        more = {"node": "retrieval", "outcome": "supplement"}
        cases = single(expected_trace=[{"node": "retrieval"}, analyze, more])
        for actual, first in (([get, analyze, more], None), ([get, more, analyze], 2),
                              ([get, dict(analyze, outcome="pass"), get], 2),
                              ([get, analyze], 3), ([get, analyze, more, more], 4)):
            with self.subTest(actual=actual):
                result = evaluate(cases, {"q": {"trace": actual}})
                mismatch = result["details"][0]["first_deviation"]
                self.assertEqual(mismatch and mismatch["position"], first)
                self.assertEqual(result["trajectory"]["match_rate"], float(first is None))

    def test_missing_run_is_not_silently_dropped(self):
        cases = single(relevant_docs=["a"], required_points=["p"], expected_trace=[{"node": "analysis"}])
        result = evaluate(cases, {})
        self.assertEqual(result["incomplete_questions"], ["q"])
        self.assertEqual(result["details"][0]["missing"], ["ranked_docs", "claims", "trace"])
        self.assertEqual(result["retrieval"]["recall_at_20"], 0)
        self.assertEqual(result["trajectory"]["match_rate"], 0)
        self.assertEqual(compare(result, result)["status"], "blocked")

    def test_invalid_input_fails_with_context(self):
        for lines in (['{"id":"a"}', '{"id":"a"}'], ['{"id":"a","id":"b"}'], ["not JSON"], ["[]"]):
            with self.assertRaisesRegex(ValueError, "rows:[12]"):
                read_rows(lines, "rows")
        with self.assertRaisesRegex(ValueError, "unknown question"):
            evaluate(single(required_points=["p"]), {"x": {}})
        with self.assertRaisesRegex(ValueError, "nonempty"):
            evaluate(single(relevant_docs=[]), {})
        for claims in ([{"id": "a", "human": "pass"}], [{"id": "a", "points": ["unknown"]}],
                       [{"id": "a"}, {"id": "a"}], None):
            with self.assertRaisesRegex(ValueError, "q:"):
                evaluate(single(required_points=["p"]), {"q": {"claims": claims}})

    def test_example_and_jsonl_cli_and_exit_codes(self):
        def replay(args, code):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(args), code)
            return json.loads(output.getvalue())

        toy = replay(["--example"], 0)
        self.assertEqual(toy["source"], "synthetic_example")
        self.assertEqual(toy["candidate"]["retrieval"]["strategies"]["dense"]["recall_at_20"], .25)
        self.assertEqual(toy["candidate"]["quality"]["support_rate"], .75)
        self.assertEqual(toy["candidate"]["trajectory"]["match_rate"], .5)
        self.assertEqual(toy["regression"]["status"], "no_regression")
        with TemporaryDirectory() as folder:
            files = {}
            for name, lines in example_files().items():
                path = Path(folder) / name
                path.write_text("".join(reversed(lines)), encoding="utf-8-sig")
                files[name] = str(path)
            cases, after, before = (files[key + ".jsonl"] for key in ("cases", "candidate", "baseline"))
            self.assertEqual(replay([cases, after, "--baseline", before], 0)["regression"], toy["regression"])
            self.assertEqual(replay([cases, before, "--baseline", after], 1)["regression"]["status"], "regressed")
            self.assertNotIn("regression", replay([cases, after], 0))
            Path(after).write_text("", encoding="utf-8")
            self.assertEqual(replay([cases, after, "--baseline", before], 1)["regression"]["status"], "blocked")
            Path(after).write_text("broken json", encoding="utf-8")
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                main([cases, after])
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
