"""Local, version-bound citation repair and a bounded editorial history.

Informed by SEER's separate screening, alternative retrieval and verification
stages. Lexical matches never constitute a semantic verdict. A replacement
only becomes supported in a subsequent pass over the entire draft.
"""
import json
import re

from .evidence import evidence_quote_candidates, stable_id
from .repair_policy import has_conflict, location_error
from .review_quality import assertion_units
from .source_selection import allowed_sources

MAX_CHANGES = 48
MAX_CANDIDATES = 3
MAX_SUGGESTIONS = 36
MAX_EXCERPT = 280


def risk_signals(claim):
    text = claim.get("claim_text") or ""
    flags = []
    if re.search(r"(?<![A-Za-z0-9_])\d+(?:[.．]\d+)?\s*[%％]?|百分点", text):
        flags.append("number")
    if re.search(r"所有|任何|均可|普遍|始终|最优|从未|全面|显著优于|\b(?:all|always|never|best)\b", text, re.I):
        flags.append("scope")
    if len(assertion_units(text)) > 1:
        flags.append("compound")
    if len(claim.get("evidence_ids") or []) > 1:
        flags.append("multiple")
    if not claim.get("evidence_ids"):
        flags.append("uncited")
    if location_error(claim):
        flags.append("location")
    return flags


def repair_kind(claim):
    if claim.get("verification_status") in {"unverified", "pending"}:
        return "retry"
    if claim.get("verification_status") == "supported":
        return "manual"
    if not claim.get("evidence_ids") or claim.get("evidence_link_errors"):
        return "relocate"
    if has_conflict(claim):
        return "conflict"
    details = claim.get("review_details") or {}
    if details.get("scope_errors") or ("scope" in risk_signals(claim) and any(
            check.get("relation") == "insufficient" for check in details.get("assertion_checks", []))):
        return "narrow"
    if location_error(claim):
        return "relocate"
    return "substantiate"


def _terms(text):
    # Don't search for a desired score. Retain F1, IoU, dataset and method names.
    text = str(text).casefold()
    words = set(re.findall(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*", text))
    words -= {"the", "of", "on", "with", "and", "in", "to", "is", "for", "by", "from"}
    for run in re.findall(r"[\u3400-\u9fff]{2,}", text):
        words.update(run[i:i + 2] for i in range(len(run) - 1))
    return words


def _index(ledger):
    for eid, source in ledger.items():
        if source.get("evidence_level") not in {"abstract", "local_text", "full_text"}:
            continue
        assets = {a["asset_id"] for a in source.get("assets", []) if a.get("asset_id")
                  and a.get("type") != "image" and (a.get("hydration") or {}).get("status") in {"complete", "partial"}}
        for candidate in evidence_quote_candidates(source):
            if candidate.get("asset_id") and candidate["asset_id"] not in assets:
                continue
            yield eid, candidate, _terms(candidate["quote"])


def _rank(claim, index, chapter_ids):
    """Prefer other lines from the same experiment. An old selection is never its own alternative."""
    bound = set(claim.get("evidence_ids") or [])
    links = claim.get("evidence_links") or []
    used = {link.get("quote_id") for link in links}
    excerpts = {(link.get("evidence_id"), link.get("quote") or link.get("selected_row_text")) for link in links}
    failed = [a.get("text", "") for a in (claim.get("review_details") or {}).get("assertion_checks", [])
              if a.get("relation") != "supports"]
    query = _terms(claim["claim_text"])
    focus = _terms(" ".join(failed))
    ranked = []
    for eid, candidate, terms in index:
        if candidate["quote_id"] in used or (eid, candidate["quote"]) in excerpts:
            continue
        common = query & terms
        if not common or (len(common) < 2 and not any(re.fullmatch(r"[a-z][\w-]+", t) for t in common)):
            continue
        origin = "same_evidence" if eid in bound else "chapter" if eid in chapter_ids else "corpus"
        score = (len(common) + len(focus & terms)) / max(1, len(query) + len(focus))
        score += {"same_evidence": .18, "chapter": .08, "corpus": 0}[origin]
        ranked.append((score, {"evidence_id": eid, "quote_id": candidate["quote_id"], "origin": origin}))
    ranked.sort(key=lambda x: (-x[0], x[1]["evidence_id"], x[1]["quote_id"]))
    # Round-robin the best matches so a long paper cannot occupy all slots.
    best, extra, seen = [], [], set()
    for _, entry in ranked:
        (extra if entry["evidence_id"] in seen else best).append(entry)
        seen.add(entry["evidence_id"])
    return (best + extra)[:MAX_CANDIDATES]


def prepare_repairs(state, problems, evidence_input):
    """Give Writer only candidates that fit the same prompt's source and quote budgets."""
    allowed = allowed_sources(state)
    ledger = {eid: row for eid, row in state["evidence_ledger"].items() if eid in allowed}
    packets = state.get("section_evidence_packets", {})
    index = list(_index(ledger)) if problems else []
    suggestions, priority, quote_ids = [], [], set()
    remaining = MAX_SUGGESTIONS
    for claim in problems:
        priority.extend(eid for eid in claim.get("evidence_ids", []) if eid in allowed)
        kind = repair_kind(claim)
        candidates = []
        if kind not in {"retry", "manual", "conflict"} and remaining > 0:
            chapter = packets.get(claim.get("section_id"), {}).get("evidence_ids", [])
            candidates = _rank(claim, index, set(chapter))[:remaining]
            remaining -= len(candidates)
            priority.extend(row["evidence_id"] for row in candidates)
            quote_ids.update(row["quote_id"] for row in candidates)
        suggestions.append({"claim_id": claim["claim_id"], "action": kind,
                            "signals": risk_signals(claim), "candidates": candidates})
    materials = evidence_input(state, list(dict.fromkeys(priority + list(ledger))), limit=1800,
                               priority_quotes=quote_ids)
    visible = {q["quote_id"] for m in materials for q in m["quote_candidates"]}
    for suggestion in suggestions:
        suggestion["candidates"] = [c for c in suggestion["candidates"] if c["quote_id"] in visible]
    return materials, suggestions


def draft_identity(claim):
    """Do not attach a later verdict to a reused claim ID or a changed document position."""
    keys = ("claim_id", "section_id", "claim_text", "evidence_ids", "evidence_links")
    return stable_id("draft_", json.dumps([claim.get(k) for k in keys], sort_keys=True, ensure_ascii=False))


def snapshot(claim):
    """Store excerpts as historical text, never as navigable links into a different draft."""
    links = claim.get("evidence_links") or []
    return {"identity": draft_identity(claim), "text": str(claim["claim_text"])[:1200],
            "status": claim.get("verification_status", "pending"),
            "reason": str(claim.get("reason") or "")[:400],
            "sources": [{"evidence_id": link.get("evidence_id"), "quote_id": link.get("quote_id"),
                         "version": link.get("document_version"),
                         "excerpt": str(link.get("quote") or link.get("selected_row_text") or "")[:MAX_EXCERPT]}
                        for link in links[:5]]}


def _candidate_snapshots(state, suggestions):
    """Freeze the few offered excerpts once. A changed ledger cannot rewrite history."""
    ids = {c["evidence_id"] for item in suggestions for c in item["candidates"]}
    sources = state.get("evidence_ledger", {})
    return {(eid, q["quote_id"]): {"title": str(sources[eid].get("title") or "")[:200],
                                    "version": sources[eid].get("document_version"),
                                    "excerpt": q["quote"][:MAX_EXCERPT]}
            for eid in ids if eid in sources for q in evidence_quote_candidates(sources[eid])}


def log_revisions(state, before, suggestions, revised, additions, rejected):
    by_id = {row["claim_id"]: row for row in suggestions}
    history = state.setdefault("revision_log", [])
    options = _candidate_snapshots(state, suggestions)
    for claim in state["claims"]:
        cid = claim["claim_id"]
        if cid not in before and cid not in additions:
            continue
        prior = before.get(cid)
        suggestion = by_id.get(cid, {})
        change = ("added" if not prior else "unchanged" if cid not in revised else
                  "citation" if prior["text"] == claim["claim_text"] else "text")
        candidates = [{**c, **options[key]} for c in suggestion.get("candidates", [])
                      if (key := (c["evidence_id"], c["quote_id"])) in options]
        history.append({"claim_id": cid, "section_id": claim["section_id"], "change": change,
                        "iteration": state.get("iteration", 0), "action": suggestion.get("action", "coverage"),
                        "signals": suggestion.get("signals", []), "candidates": candidates,
                        "before": prior, "after": snapshot(claim), "rejection": rejected.get(cid),
                        "recheck": "pending" if change != "unchanged" else "unchanged"})
    if len(history) > MAX_CHANGES:
        state["omitted_revision_count"] = state.get("omitted_revision_count", 0) + len(history) - MAX_CHANGES
        del history[:-MAX_CHANGES]


def confirm_revisions(state):
    """Only a fresh full review can close a pending edit. Allow a technical retry."""
    current = {claim["claim_id"]: claim for claim in state["claims"]}
    for event in state.get("revision_log", []):
        if event["recheck"] not in {"pending", "unverified"}:
            continue
        claim = current.get(event["claim_id"])
        if not claim or draft_identity(claim) != event["after"]["identity"]:
            event["recheck"] = "superseded"
            continue
        event["recheck"] = claim["verification_status"]
        event["after"] = snapshot(claim)
