"""Select distinct sources for the manuscript without discarding retrieval evidence."""
from .evidence import research_sources, source_groups
from .writing_brief import writing_brief


def readable_ids(ledger):
    """Use the same evidence threshold in analysis, writing and display."""
    return {eid for eid, e in ledger.items()
            if e.get("evidence_level") != "metadata" and len((e.get("content") or "").strip()) >= 80}


def source_count(papers, evidence_ids):
    selected = set(evidence_ids)
    return sum(not selected.isdisjoint(p.get("evidence_ids", [])) for p in papers)


def diversify(evidence_ids, ledger, limit):
    """Prefer the first relevant hit from each source before repeated chunks."""
    first, rest, seen = [], [], set()
    groups = source_groups(ledger.values())
    for eid in dict.fromkeys(evidence_ids):
        raw = ledger[eid].get("source_id") or eid
        identity = groups.get(raw, raw)
        (rest if identity in seen else first).append(eid)
        seen.add(identity)
    return (first + rest)[:limit]


def representative_limit(state):
    brief = state.get("writing_brief") or writing_brief(state.get("query") or "")
    return brief.get("representative_limit")


def select_representatives(state, packets):
    """Greedy chapter coverage, then method diversity and recorded source order.

    Keep sources for supported claims when a revision follows supplementary
    retrieval. Selection never upgrades a section's semantic coverage.
    """
    limit = representative_limit(state)
    state.pop("writing_selection", None)
    if not limit:
        return
    papers = research_sources(state)
    readable = readable_ids(state["evidence_ledger"])
    tags = state.get("corpus_statistics", {}).get("paper_tags", {})
    required = {eid for claim in state.get("claims", [])
                if claim.get("verification_status") == "supported" for eid in claim.get("evidence_ids", [])}
    candidates = []
    for paper in papers:
        ids = [eid for eid in paper["evidence_ids"] if eid in readable]
        if not ids:
            continue
        # Only a non-missing chapter match can earn a coverage point.
        matched = {sid for sid, p in packets.items() if p.get("basis") != "shared" and
                   p.get("coverage") != "missing" and not set(ids).isdisjoint(p["evidence_ids"])}
        direct = {sid for sid in matched if packets[sid].get("basis") == "analysis"}
        keywords = set(tags.get(paper["source_id"], []))
        candidates.append((ids, matched, direct, keywords))
    selected, covered, methods = [], set(), set()
    while candidates and len(selected) < limit:
        def priority(row):
            ids, matched, direct, keywords = row
            return (not required.isdisjoint(ids), len(direct - covered), len(matched - covered),
                    len(keywords - methods), len(direct), len(matched))
        chosen = max(candidates, key=priority)
        candidates.remove(chosen)
        ids, matched, direct, keywords = chosen
        selected.append({"evidence_ids": ids, "sections": sorted(matched),
                         "direct": sorted(direct), "pinned": not required.isdisjoint(ids),
                         "new_methods": sorted(keywords - methods)})
        covered.update(matched)
        methods.update(keywords)
    state["writing_selection"] = selected
    allowed = {eid for row in selected for eid in row["evidence_ids"]}
    for packet in packets.values():
        original = packet["evidence_ids"]
        kept = [eid for eid in original if eid in allowed]
        if kept == original:
            continue
        packet["evidence_ids"] = kept or diversify(
            [eid for row in selected for eid in row["evidence_ids"]], state["evidence_ledger"], 18)
        if not kept:
            packet.update(coverage="missing", basis="shared",
                          reason="在代表文献篇数上限内未保留直接证据，所列材料仅供说明边界。")
        elif packet.get("coverage") == "sufficient":
            packet.update(coverage="partial", reason="依照篇数上限选取部分材料，需再次核对本章要求。")


def allowed_sources(state):
    selection = state.get("writing_selection")
    if selection is None:
        return set(state.get("evidence_ledger", {}))
    return {eid for row in selection for eid in row["evidence_ids"]}
