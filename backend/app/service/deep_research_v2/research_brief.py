"""Public, replayable research view derived from the same state as the report."""
from collections import Counter
from copy import deepcopy

from .citation_repair import risk_signals
from .evidence import research_sources
from .source_selection import readable_ids, source_count


def build_research_brief(state):
    """Keep a small projection; do not serialize prompts, manual notes or past checkpoints."""
    papers = research_sources(state)
    ledger = state.get("evidence_ledger", {})
    readable = readable_ids(ledger)
    # A cancellation or a legacy checkpoint can carry an id before its body exists.
    claims = [row for row in state.get("claims") or [] if isinstance(row, dict) and row.get("claim_id")]
    cited = {eid for claim in claims for eid in claim.get("evidence_ids", []) if eid in ledger}
    assessment = state.get("evidence_assessment", {})
    stats = state.get("corpus_statistics", {})
    links = state.get("retrieval_evidence_links", {})
    packets = state.get("section_evidence_packets", {})
    sections = []
    for section in state.get("outline") or state.get("science_sections") or []:
        if not isinstance(section, dict) or not section.get("id"):
            continue
        sid = section["id"]
        packet = packets.get(sid, {})
        presented = state.get("writer_material_ids", {}).get(sid, packet.get("evidence_ids", []))
        ids = [eid for eid in presented if eid in readable]
        used = [c for c in claims if c.get("section_id") == sid]
        retrieved = {eid for eid in ledger if sid in links.get(eid, {}).get("section_ids", [])}
        sections.append({
            "id": sid, "title": section.get("title", ""), "question": section.get("description", ""),
            "queries": section.get("search_queries", [])[:2],
            "retrieved": source_count(papers, retrieved),
            "coverage": packet.get("coverage", "unassessed"), "reason": str(packet.get("reason") or "")[:320],
            "basis": packet.get("basis", "unknown"), "evidence_ids": ids,
            "sources": source_count(papers, ids), "claims": len(used),
            "cited": source_count(papers, {eid for c in used for eid in c.get("evidence_ids", []) if eid in ledger}),
            "supported": sum(c.get("verification_status") == "supported" for c in used),
        })
    signals = {c["claim_id"]: risk_signals(c) for c in claims}
    # Expose only routing and aggregate counters, not local provider diagnostics.
    trace = [{key: row[key] for key in ("node", "outcome", "iteration", "checked", "total",
              "unsupported", "omitted", "blocked", "missing", "new_evidence", "additions", "targets") if key in row}
             for row in state.get("decision_trace", [])[-36:]]
    result = {
        "query": state.get("query", ""), "writing": state.get("writing_brief", {}),
        "scope": "mixed" if state.get("search_local") and state.get("search_web", True) else
                 "local" if state.get("search_local") else "public" if state.get("search_web", True) else "none",
        "sources": len(papers), "fragments": len(ledger), "readable_sources": source_count(papers, readable),
        "cited_sources": source_count(papers, cited), "readable_fragments": len(readable),
        "levels": dict(Counter(p.get("evidence_level") or "metadata" for p in papers)),
        "comparisons": state.get("comparison_rows", []),
        "selection": state.get("writing_selection", []),
        "sections": sections, "paper_tags": stats.get("paper_tags", {}),
        "year_distribution": stats.get("year_distribution", {}), "method_mentions": stats.get("method_mentions", {}),
        "limitations": [str(item)[:300] for item in assessment.get("limitations", [])[:10]],
        "gaps": list(assessment.get("missing_questions", []))[:20],
        "task_status": state.get("task_coverage_review", {}).get("status", "pending"),
        "signals": signals, "trace": trace,
        "revisions": state.get("revision_log", []), "omitted_revisions": state.get("omitted_revision_count", 0),
        "analysis_searches": state.get("analysis_search_round", 0), "review_searches": state.get("review_search_round", 0),
        "body_chars": sum(len(c.get("claim_text") or "") for c in claims),
    }
    return deepcopy(result)
