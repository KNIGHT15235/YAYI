"""Enforce the scope of a scientific revision before changing the current draft."""
import re
from collections import Counter

from .evidence import normalize_paragraph
from .manual_review import body_key
from .review_quality import build_review_materials


def addition_sections(state):
    """A new review must identify the omitted section. Older checkpoints only stored reasons."""
    reasons = state.get("review_revision_requests") or []
    if not reasons:
        return set()
    sections = {section["id"] for section in state.get("science_sections", [])}
    if "review_addition_targets" not in state:
        # An old free-text request can only identify a chapter unambiguously in a single-section draft.
        return sections if len(sections) == 1 else set()
    return sections & {target["section_id"] for target in state["review_addition_targets"]
                       if target.get("reason") in reasons}


def _paragraph(state, edit, section_id, ordinal, readable):
    text, ids = edit.get("text"), edit.get("evidence_ids")
    if (not isinstance(text, str) or not isinstance(ids, list) or not ids
            or any(not isinstance(eid, str) or eid not in readable for eid in ids)):
        return None
    row = normalize_paragraph(state, text, ids, section_id, ordinal, evidence_links=edit.get("evidence_links"))
    body = row["claim_text"]
    # One model item cannot introduce a heading or several paragraphs.
    if (not body or row["evidence_link_errors"]
            or re.search(r"(?im)^\s*(?:#{1,6}(?:\s|$)|[-=]+\s*$)|<\s*/?h[1-6]\b|\n\s*\n", body)):
        return None
    return row


def apply_revision(state, result, problems, materials):
    """Validate against the evidence supplied to Writer. Review still decides factual support."""
    claims = state["claims"]
    allowed = {c["claim_id"] for c in problems}
    ids = Counter(c["claim_id"] for c in claims)
    readable = {item["evidence_id"] for item in build_review_materials(materials)
                if item["availability"]["content_available"]}
    texts = {body_key(c["claim_text"]) for c in claims}
    revisions = result.get("revisions")
    edits = {}
    for edit in revisions if isinstance(revisions, list) else []:
        cid = edit.get("claim_id") if isinstance(edit, dict) else None
        if isinstance(cid, str) and cid in allowed and ids[cid] == 1:
            # Multiple answers for one ID are ambiguous, even if the last looks valid.
            edits[cid] = edit if cid not in edits else None

    replacements = {}
    for ordinal, claim in enumerate(claims):
        cid, sid = claim["claim_id"], claim["section_id"]
        edit = edits.get(cid)
        if not edit or edit.get("section_id", sid) != sid:
            continue
        replacement = _paragraph(state, edit, sid, ordinal, readable)
        if not replacement:
            continue
        key = body_key(replacement["claim_text"])
        if key == body_key(claim["claim_text"]):
            replacement["claim_text"] = claim["claim_text"]
            if (claim.get("evidence_ids") == replacement["evidence_ids"]
                    and claim.get("evidence_links") == replacement["evidence_links"]
                    and not claim.get("evidence_link_errors")):
                continue
        elif key in texts:
            continue
        replacement["claim_id"] = cid
        replacements[cid] = replacement
        texts.add(key)

    sections = addition_sections(state)
    additions = result.get("additions")
    accepted = []
    for item in additions[:6] if isinstance(additions, list) else []:
        sid = item.get("section_id") if isinstance(item, dict) else None
        if not isinstance(sid, str) or sid not in sections:
            continue
        row = _paragraph(state, item, sid, len(claims) + len(accepted), readable)
        if not row or row["claim_id"] in ids or body_key(row["claim_text"]) in texts:
            continue
        accepted.append(row)
        texts.add(body_key(row["claim_text"]))
        ids[row["claim_id"]] += 1
    # Commit after validation so an exception cannot leave a half-edited, still-approved draft.
    for claim in claims:
        replacement = replacements.get(claim["claim_id"])
        if replacement:
            claim.clear()
            claim.update(replacement)
    claims.extend(accepted)
    return set(replacements)
