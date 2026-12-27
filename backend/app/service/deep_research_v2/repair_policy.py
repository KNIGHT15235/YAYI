"""Deterministic constraints shared by scientific analysis, review and revision."""
import json
import re

from .evidence import stable_id
from .science_retrieval import focus_query, query_key


QUANTITATIVE_METRIC_PATTERN = (
    r"(?<![A-Za-z0-9_])(?:F1|IoU|AUROC|AUC|AUPRC|RMSE|MAE|mAP)(?![A-Za-z0-9_])|"
    r"精度|准确率|召回率|定量|量化|性能排名|性能比较|性能对比|实验结果对比|"
    r"benchmark|accuracy|quantitative|performance\s+(?:compar|rank)|"
    # ASCII token boundaries also accept metrics embedded in Chinese sentences.
    r"(?<![A-Za-z0-9_])(?:recall|precision)\s*@\s*(?:\d+|k)(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_])(?:MRR|nDCG)(?:\s*@\s*(?:\d+|k))?(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_])(?:latency|latencies|p(?:50|75|90|95|99)(?:\.\d+)?)(?![A-Za-z0-9_])|"
    r"延迟|时延|百分点|percentage\s+points?"
)


def positive_requirements(query):
    """Exclude explicit opt-outs without treating an unverified hypothesis as a request."""
    return re.sub(r"(?:无需|不必|不要|不用|不需要|不要求|不比较|不讨论|不考虑|"
                  r"\b(?:do not|don't|no need to|without)\s+)[^，。；;,\n!?！？]*", "\n", query, flags=re.I)


def excluded_metric(query, text):
    """A positive quote for one metric cannot authorize an opted-out metric."""
    requested = positive_requirements(query)
    if requested == query:
        return False

    def metrics(value):
        return {query_key(m.group()) for m in re.finditer(QUANTITATIVE_METRIC_PATTERN, value, re.I)}

    return bool((metrics(query) - metrics(requested)) & metrics(text))


def has_conflict(claim):
    details = claim.get("review_details", {})
    return (claim.get("verification_status") == "contradicted"
            or any(item.get("relation") == "contradicts" for key in ("evidence_checks", "assertion_checks")
                   for item in details.get(key, [])))


def location_error(claim):
    return bool(claim.get("evidence_link_errors") or any(
        item.get("relation") != "supports" for item in claim.get("review_details", {}).get("location_checks", [])))


def new_conflicts(state):
    """Deduplicate each dispute independently of other claims in this review batch."""
    ledger = state["evidence_ledger"]
    requested = {a["claim_id"] for a in state.get("review_repair_actions", []) if a["action"] == "reanalyze"}
    history = state.setdefault("repair_analysis_history", [])
    previous = set(history)
    batch, keys = [], {}
    for claim in state["claims"]:
        cid = claim["claim_id"]
        if not (has_conflict(claim) or (cid in requested and not location_error(claim))):
            continue
        ids = claim.get("evidence_ids") or []
        if not ids or any(eid not in ledger for eid in ids):
            continue  # Broken references call for citation repair, not a factual dispute.
        sources = [(eid, ledger[eid].get("content_hash")) for eid in ids]
        batch.append((cid, claim["claim_text"], sources))
        disputed = [check["text"] for check in claim.get("review_details", {}).get("assertion_checks", [])
                    if check.get("relation") == "contradicts" and check.get("text")]
        texts = sorted(" ".join(text.split()) for text in disputed or [claim["claim_text"]])
        keys[cid] = stable_id("dispute_", json.dumps([cid, texts, sorted(sources)]))
    # Old checkpoints hold one digest for the whole batch. Migrate an exact match.
    legacy_match = stable_id("conflict_", json.dumps(batch, sort_keys=True)) in previous
    fresh = [cid for cid, key in keys.items() if key not in previous]
    history.extend(keys[cid] for cid in fresh)
    return [] if legacy_match else sorted(fresh)


def last_revision_unchanged(state):
    """An intervening verification retry does not constitute a new revision."""
    for step in reversed(state.get("decision_trace", [])):
        if step.get("node") == "review" and step.get("outcome") == "retry":
            continue
        return step.get("node") == "revision" and step.get("outcome") == "unchanged"
    return False


def record_decision(state, node, outcome, **details):
    """Keep routing decisions in the checkpoint, independent of transient SSE messages."""
    state.setdefault("decision_trace", []).append({
        "node": node, "outcome": outcome, "iteration": state.get("iteration", 0), **details,
    })


def search_key(state, query):
    data = {"original_query": state["query"]}
    focus = focus_query(data, query)
    return query_key(focus) if focus else "__initial__"


def prior_queries(state):
    # Both branches issue a task to the same enabled sources. Web recursion alone
    # does not exhaust a local lookup, so only merge web-only keys in web mode.
    used = {search_key(state, row["query"])
            for name in ("analysis_search_history", "review_search_history")
            for row in state.get(name, []) if row.get("query")}
    if state.get("search_web", True) and not state.get("search_local", False):
        used.update((state.get("science_retrieval") or {}).get("visited", []))
    return used


def prior_requirements(state):
    # Complementary queries may share a quote in one batch, never across rounds.
    return {query_key(item["user_requirement_quote"])
            for name in ("analysis_search_history", "review_search_history")
            for item in state.get(name, []) if item.get("user_requirement_quote")}


def search_rejection(state, query, quote, *, key, used, searched):
    """Apply the same neutrality and history checks before and after writing."""
    if re.search(r"\d\s*(?:[%％]|个百分点|percent(?:age)?\b)|百分之\s*[零一二三四五六七八九十百\d]|"
                 r"(?<![A-Za-z0-9_])(?:ev|claim|asset|quote|task|src|analysis_search)_[\w-]+|"
                 rf"(?:{QUANTITATIVE_METRIC_PATTERN})\s*(?:[=＝:：]|为|达到)\s*\d", query, re.I):
        return "result_or_internal_id_in_query"
    if excluded_metric(state["query"], query):
        return "excluded_metric"
    if not key or key in used:
        return "duplicate_query"
    if quote and query_key(quote) in searched:
        return "already_searched_requirement"
    return None


def review_candidates(state, tasks):
    """No reworded second attempt at an already searched user requirement."""
    searched = prior_requirements(state)
    used = prior_queries(state)
    accepted = []
    rejected = []
    for task in tasks:
        key = search_key(state, task["query"])
        reason = search_rejection(state, task["query"], task["user_requirement_quote"],
                                  key=key, used=used, searched=searched)
        if not reason and len(accepted) >= 3:
            reason = "batch_limit"
        if reason:
            rejected.append({"claim_id": task.get("claim_id"), "reason": reason})
            continue
        accepted.append({**task, "query_key": key, "authorized_by": "review",
                         "iteration": state.get("iteration", 0)})
        used.add(key)
    state["skipped_review_searches"] = rejected
    return accepted


def claim_search_allowed(claim, *, quantitative):
    """A writer's unsupported extra detail is not a new research objective."""
    if not claim or claim.get("verification_status") != "insufficient":
        return False
    details = claim.get("review_details", {})
    if (details.get("scope_errors") or details.get("reason_code") == "scope_overreach"
            or location_error(claim) or has_conflict(claim)):
        return False
    # A requested comparison can still need the primary data. Unsupported
    # universal rankings and promotional assertions must always be narrowed.
    text = claim.get("claim_text", "")
    if re.search(r"所有.{0,20}(?:均|都|最优|领先)|全面领先|始终优于|普遍优于|"
                 r"\b(?:always (?:outperforms?|better)|on (?:all|every) datasets?)\b", text, re.I):
        return False
    if re.search(r"\d\s*[%％]|排名|最优|领先|显著优于", text):
        return quantitative
    return True


def conflict_targets(state):
    requested = set(state.get("reanalysis_claim_ids", []))
    targets = []
    for claim in state.get("claims", []):
        if claim["claim_id"] not in requested:
            continue
        target = {k: claim.get(k) for k in ("claim_id", "claim_text", "evidence_ids", "reason")}
        details = claim.get("review_details", {})
        target["disputed_assertions"] = [c["text"] for c in details.get("assertion_checks", [])
                                         if c.get("relation") == "contradicts" and c.get("text")]
        target["excerpts"] = [{"evidence_id": link["evidence_id"], "excerpt": link["excerpt"]}
                              for link in details.get("location_checks", []) if link.get("readable") and link.get("excerpt")]
        targets.append(target)
    return targets


def conflict_findings(targets, reflection):
    """Only accept analyses bound to the conflicting claim and its cited sources."""
    rows = reflection.get("conflict_reviews")
    rows = rows if isinstance(rows, list) else []
    findings = []
    for target in targets:
        cid = target["claim_id"]
        matching = [r for r in rows if isinstance(r, dict) and r.get("claim_id") == cid]
        row = matching[0] if len(matching) == 1 else {}
        ids = row.get("evidence_ids")
        if (target.get("readable", True)
                and row.get("decision") in ("different_settings", "conflict", "incorrect_statement")
                and isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids)
                and set(ids) == set(target.get("evidence_ids") or [])
                and isinstance(row.get("reason"), str) and row["reason"].strip()):
            findings.append({"claim_id": cid, "decision": row["decision"],
                             "reason": row["reason"][:600], "evidence_ids": list(dict.fromkeys(ids))})
        else:
            findings.append({"claim_id": cid, "decision": "unresolved", "evidence_ids": [],
                             "reason": "缺少可核对的冲突分析，保留分歧或明确未知，不能推断胜负。"})
    return findings
