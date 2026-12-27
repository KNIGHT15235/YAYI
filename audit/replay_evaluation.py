"""Score frozen JSONL records offline. No model calls or use of runtime verdicts as labels.

python audit/replay_evaluation.py cases.jsonl candidate.jsonl [--baseline baseline.jsonl]
python audit/replay_evaluation.py --example
"""
import argparse
import json
import sys
from collections import Counter
from itertools import zip_longest
from pathlib import Path


LABELS = ("supported", "unsupported", "uncertain")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def identifiers(values, field):
    require(isinstance(values, list) and all(map(identifier, values)),
            f"{field} must be a list of nonempty string IDs")
    return list(dict.fromkeys(values))


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def read_rows(lines, source):
    rows = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=unique_keys)
            require(isinstance(row, dict) and identifier(row.get("id")), "invalid or missing id")
            require(row["id"] not in rows, f"duplicate question id {row['id']}")
            rows[row["id"]] = row
        except ValueError as exc:
            raise ValueError(f"{source}:{number}: {exc}") from exc
    return rows


def load_rows(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return read_rows(stream, path)


def steps(items, expected=False):
    require(isinstance(items, list), "trace must be an ordered list")
    result = []
    for event in items:
        require(isinstance(event, dict) and identifier(event.get("node")), "invalid trace node")
        step = {"node": event["node"]}
        if not expected or "outcome" in event:
            require(identifier(event.get("outcome")), "invalid trace outcome")
            step["outcome"] = event["outcome"]
        result.append(step)
    return result


def blind_record(qid, state):
    """Select just the text/evidence needed by an independent rater.

    No automatic verdict, review suggestions, account metadata or traces are
    sent to that rater. Source content still belongs in its authorized environment.
    """
    require(identifier(qid), "invalid case id")
    ledger = state.get("evidence_ledger", {})
    claims, evidence = [], {}
    for c in state.get("claims", []):
        ids = identifiers(c.get("evidence_ids", []), "evidence_ids")
        links = [{k: link[k] for k in ("evidence_id", "asset_id", "quote", "text_span", "selected_row_text")
                  if k in link} for link in c.get("evidence_links", [])]
        require(all(link.get("evidence_id") in ids for link in links), "foreign evidence link")
        claims.append({"id": c["claim_id"], "text": c["claim_text"], "evidence_ids": ids, "links": links})
        for eid in ids:
            require(eid in ledger, f"missing cited material {eid}")
            row = ledger[eid]
            evidence[eid] = {k: row[k] for k in ("content", "evidence_level", "year") if k in row}
            evidence[eid]["assets"] = [{k: a[k] for k in ("asset_id", "type", "content", "context_text",
                                                           "content_truncated") if k in a and isinstance(a[k], (str, bool))}
                                        for a in row.get("assets", []) if a.get("type") in ("table", "formula")]
    return {"id": qid, "claims": claims, "evidence": evidence}


def replay_record(qid, state, annotations, *, ranked_docs=None):
    """Join independent labels by claim id. Do not infer ranking from bibliography order."""
    source = blind_record(qid, state)
    ids = [c["id"] for c in source["claims"]]
    require(len(set(ids)) == len(ids) and set(annotations) == set(ids), "annotations must match current claims")
    claims = []
    for c in source["claims"]:
        note = annotations[c["id"]]
        require(note.get("text") == c["text"], "label belongs to another draft")
        require(note.get("links") == c["links"] and note.get("evidence_ids") == c["evidence_ids"],
                "label belongs to different references")
        claims.append({"id": c["id"], **{k: note[k] for k in ("human", "judge", "points") if k in note}})
    result = {"id": qid, "claims": claims}
    if "decision_trace" in state:
        result["trace"] = steps(state["decision_trace"])
    if ranked_docs is not None:
        result["ranked_docs"] = identifiers(ranked_docs, "ranked_docs")
    return result


def first_deviation(expected, actual):
    for position, (want, got) in enumerate(zip_longest(expected, actual), 1):
        if want is None or got is None or any(got[k] != v for k, v in want.items()):
            return {"position": position, "expected": want, "actual": got}
    return None


def score_retrieval(relevant, row):
    # Multiple chunks of the same paper occupy ONE position, before applying K.
    top = identifiers(row.get("ranked_docs", []), "ranked_docs")[:20]
    missing = sorted(relevant.difference(top))
    result = {"relevant": len(relevant), "matched": len(relevant) - len(missing),
              "missing_docs": missing, "recall_at_20": (len(relevant) - len(missing)) / len(relevant)}
    strategies = row.get("strategies", {})
    require(isinstance(strategies, dict) and all(map(identifier, strategies)), "invalid strategies")
    result["strategies"] = {
        name: len(relevant.intersection(identifiers(ranking, name)[:20])) / len(relevant)
        for name, ranking in strategies.items()
    }
    return result


def score_claims(required, claims, pairs):
    require(isinstance(claims, list), "claims must be a list")
    labels, seen, covered = Counter(), set(), set()
    for claim in claims:
        require(isinstance(claim, dict) and identifier(claim.get("id")), "invalid claim id")
        cid = claim["id"]
        require(cid not in seen, f"duplicate claim id {cid}")
        seen.add(cid)
        for key in ("human", "judge"):
            if key in claim:
                require(claim[key] in LABELS, f"{cid}: invalid {key} label")
        human = claim.get("human", "unlabeled")
        labels[human] += 1
        if "human" in claim and "judge" in claim:
            pairs[(human, claim["judge"])] += 1
        points = set(identifiers(claim.get("points", []), f"{cid}.points"))
        require(points <= required, f"{cid}: unknown required points {sorted(points - required)}")
        if human == "supported":
            covered.update(points)
    return {"claims": len(seen), **{label: labels[label] for label in (*LABELS, "unlabeled")},
            "missing_points": sorted(required - covered), "coverage": len(covered) / len(required)}


def score_one(case, row, pairs):
    require(identifier(case.get("question")), "missing question")
    missing = []
    result = {"id": case["id"], "missing": missing}
    for key, field in (("relevant_docs", "ranked_docs"), ("required_points", "claims"),
                       ("expected_trace", "trace")):
        if key not in case:
            continue
        require(isinstance(case[key], list) and case[key], f"{key} must be a nonempty list")
        if field not in row:
            missing.append(field)
        if key == "relevant_docs":
            result["retrieval"] = score_retrieval(set(identifiers(case[key], key)), row)
        elif key == "required_points":
            result["quality"] = score_claims(set(identifiers(case[key], key)), row.get(field, []), pairs)
            if result["quality"]["unlabeled"]:
                missing.append("human")
        else:
            result["first_deviation"] = first_deviation(steps(case[key], True), steps(row.get(field, [])))
    require(len(result) > 2, "no evaluation targets declared")
    return result


def mean(values):
    return sum(values) / len(values) if values else None


def evaluate(cases, runs):
    require(cases, "empty case set")
    extra = runs.keys() - cases.keys()
    require(not extra, f"unknown question IDs: {sorted(extra)}")
    pairs = Counter()
    details = []
    for qid, case in cases.items():
        try:
            details.append(score_one(case, runs.get(qid, {}), pairs))
        except ValueError as exc:
            raise ValueError(f"{qid}: {exc}") from exc

    retrieval = [d["retrieval"] for d in details if "retrieval" in d]
    quality = [d["quality"] for d in details if "quality" in d]
    deviations = [d["first_deviation"] for d in details if "first_deviation" in d]
    strategies = {}
    for name in sorted({key for r in retrieval for key in r["strategies"]}):
        values = [r["strategies"][name] for r in retrieval if name in r["strategies"]]
        # Never compare strategy averages over different question sets.
        strategies[name] = {"questions": len(values),
                            "recall_at_20": mean(values) if len(values) == len(retrieval) else None}

    counts = {key: sum(q[key] for q in quality) for key in ("claims", *LABELS, "unlabeled")}
    support = counts["supported"] / max(1, counts["claims"]) if quality else None
    paired = sum(pairs.values())
    agreements = sum(pairs[label, label] for label in LABELS)
    return {
        "questions": len(cases),
        "incomplete_questions": [d["id"] for d in details if d["missing"]],
        "retrieval": {"questions": len(retrieval), "strategies": strategies,
                      "recall_at_20": mean([r["recall_at_20"] for r in retrieval])},
        "quality": {"questions": len(quality), **counts,
                    "support_rate": support, "required_coverage": mean([q["coverage"] for q in quality])},
        "judge_check": {"paired": paired, "agreed": agreements,
                        "agreement": agreements / paired if paired else None,
                        "by_human_then_judge": {h: {j: pairs[h, j] for j in LABELS} for h in LABELS}},
        "trajectory": {"questions": len(deviations), "match_rate": mean([d is None for d in deviations])},
        "details": details,
    }


def compare(candidate, baseline):
    if candidate["incomplete_questions"] or baseline["incomplete_questions"]:
        return {"status": "blocked", "reason": "incomplete_questions"}
    changes = {}
    for layer, metric in (("retrieval", "recall_at_20"), ("quality", "support_rate"),
                          ("quality", "required_coverage"), ("trajectory", "match_rate")):
        if candidate[layer][metric] is not None:
            changes[metric] = candidate[layer][metric] - baseline[layer][metric]
    # A better average on another question must not hide a deleted required answer.
    lost = {}
    for after, before in zip(candidate["details"], baseline["details"]):
        if "quality" in after:
            points = set(after["quality"]["missing_points"]) - set(before["quality"]["missing_points"])
            if points:
                lost[after["id"]] = sorted(points)
    worse = [key for key, delta in changes.items() if delta < -1e-12]
    return {"status": "regressed" if worse or lost else "no_regression",
            "delta": changes, "lower_metrics": worse, "lost_required_points": lost}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="?")
    parser.add_argument("candidate", nargs="?")
    parser.add_argument("--baseline")
    parser.add_argument("--example", action="store_true", help="use handwritten synthetic fixtures")
    args = parser.parse_args(argv)
    if args.example and (args.cases or args.candidate or args.baseline):
        parser.error("--example cannot be combined with input files")
    if not args.example and not (args.cases and args.candidate):
        parser.error("provide cases.jsonl and candidate.jsonl, or --example")
    try:
        if args.example:
            if __package__:
                from .replay_example import example_files
            else:
                from replay_example import example_files
            files = example_files()
            cases, candidate, baseline = [read_rows(files[name], name) for name in
                                          ("cases.jsonl", "candidate.jsonl", "baseline.jsonl")]
        else:
            cases, candidate = load_rows(args.cases), load_rows(args.candidate)
            baseline = load_rows(args.baseline) if args.baseline else None
        result = {"source": "synthetic_example" if args.example else "input_files",
                  "candidate": evaluate(cases, candidate)}
        if baseline is not None:
            result["baseline"] = evaluate(cases, baseline)
            result["regression"] = compare(result["candidate"], result["baseline"])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    failed = result["candidate"]["incomplete_questions"] or (
        baseline is not None and result["regression"]["status"] != "no_regression")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
