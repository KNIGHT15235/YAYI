"""Deterministic constraints shared by scientific analysis, review and revision."""
import re

from .science_retrieval import focus_query, query_key


def positive_requirements(query):
    """Exclude explicit opt-outs without treating an unverified hypothesis as a request."""
    return re.sub(r"(?:无需|不必|不要|不用|不需要|不要求|不比较|不讨论|不考虑|"
                  r"\b(?:do not|don't|no need to|without)\s+)[^，。；;,\n!?！？]*", "\n", query, flags=re.I)


def has_conflict(claim):
    details = claim.get("review_details", {})
    return (claim.get("verification_status") == "contradicted"
            or any(item.get("relation") == "contradicts" for key in ("evidence_checks", "assertion_checks")
                   for item in details.get(key, [])))


def location_error(claim):
    return bool(claim.get("evidence_link_errors") or any(
        item.get("relation") != "supports" for item in claim.get("review_details", {}).get("location_checks", [])))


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


def review_candidates(state, tasks):
    """No reworded second attempt at an already searched user requirement."""
    searched = {query_key(item["user_requirement_quote"])
                for name in ("analysis_search_history", "review_search_history")
                for item in state.get(name, []) if item.get("user_requirement_quote")}
    used = prior_queries(state)
    accepted = []
    rejected = []
    for task in tasks:
        key = search_key(state, task["query"])
        anchor = query_key(task["user_requirement_quote"])
        if re.search(r"\d\s*[%％]|\b(?:ev|claim|asset)_[\w-]+", task["query"], re.I):
            reason = "result_or_internal_id_in_query"
        elif not key or key in used:
            reason = "duplicate_query"
        elif anchor and anchor in searched:
            reason = "already_searched_requirement"
        elif len(accepted) >= 3:
            reason = "batch_limit"
        else:
            accepted.append({**task, "query_key": key, "authorized_by": "review",
                             "iteration": state.get("iteration", 0)})
            used.add(key)
            continue
        rejected.append({"claim_id": task.get("claim_id"), "reason": reason})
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
