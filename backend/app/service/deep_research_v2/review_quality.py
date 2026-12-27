"""Check what the reviewer actually read, separately from citation positions.

This is a conservative contract, not a second factual oracle. A valid response
still needs semantic review. Corpus search cannot establish universal absence.
"""
import re
from collections import Counter

REVIEW_CONTRACT_VERSION = 3
STATUSES = {"supported", "contradicted", "insufficient", "unverified"}
RELATIONS = {"supports", "contradicts", "insufficient", "unreadable"}
REASON_CODES = {"content_checked", "content_unavailable", "semantic_uncertain"}


def build_review_materials(evidence_rows):
    """Describe only the exact bounded content in this request, not full ledger.

    Location-specific readings are supplied separately per claim. Asset
    content retains hydration/omission boundaries.
    """
    materials = []
    for row in evidence_rows:
        text = str(row.get("text") or "")
        level = row.get("evidence_level") or "metadata"
        text_readable = bool(text.strip()) and level != "metadata"
        assets = [{key: asset[key] for key in ("asset_id", "type", "content", "context_text", "content_truncated", "hydration") if key in asset}
                  for asset in row.get("assets") or [] if isinstance(asset, dict)]
        readable_assets = [a for a in assets if a.get("type") != "image"
                           and str(a.get("content") or a.get("context_text") or "").strip()
                           and (a.get("hydration") or {}).get("status") in {"complete", "partial"}]
        availability = {
            "text_available": text_readable, "text_chars": len(text),
            "content_available": text_readable or bool(readable_assets),
            "text_truncated": bool(row.get("text_truncated")),
            "readable_asset_ids": [a.get("asset_id") for a in readable_assets],
            "visual_content_verified": False,
            "assets_omitted_for_budget": row.get("assets_omitted_for_budget", 0),
        }
        materials.append({"evidence_id": row["evidence_id"], "title": row.get("title"),
                          "year": row.get("year"), "evidence_level": level,
                          "text": text, "text_truncated": bool(row.get("text_truncated")),
                          "assets": assets, "availability": availability})
    return materials


def assertion_units(text):
    """Stable, ordered coverage slots, not an NLP claim of atomicity.

    The reviewer still reads the whole paragraph for subjects, qualifications
    and any conjunctions left inside a slot. Never drop a short numeric clause.
    """
    parts = re.split(r"[。！？；;!?\n，]+|(?<!\d),|,(?!\d)|(?<=\.)\s+|"
                     r"(?=并且|而且|同时|但是|但在|(?<![并而])且\w)|"
                     r"\s+(?=(?:but|whereas|and)\s)", str(text), flags=re.I)
    return [{"assertion_id": f"A{i}", "text": part}
            for i, part in enumerate(filter(None, (s.strip() for s in parts)), 1)]


def build_review_claim(claim, materials):
    """Expose only current, revalidated pointers; no writer verdicts or prior reviews."""
    by_id = {m["evidence_id"]: m for m in materials}
    current = {key: claim.get(key) for key in ("claim_id", "section_id", "claim_text", "evidence_ids")}
    current["assertions"] = assertion_units(claim["claim_text"])
    locations = []
    for i, link in enumerate(claim.get("evidence_links") or [], 1):
        if link.get("verification") != "validated":
            continue
        target = {key: link[key] for key in ("evidence_id", "asset_id", "quote_id", "locator", "text_span") if key in link}
        material = by_id.get(link["evidence_id"], {})
        available = material.get("availability", {})
        aid = link.get("asset_id")
        asset = next((a for a in material.get("assets", []) if aid and a.get("asset_id") == aid), {})
        readable = aid in available.get("readable_asset_ids", []) if aid else available.get("text_available", False)
        visible = (asset.get("content") or asset.get("context_text")) if aid else material.get("text")
        excerpt = link.get("quote")
        if excerpt is not None:
            readable = readable and bool(excerpt) and excerpt in (visible or "")
        elif "selected_row_text" in link:
            excerpt = link["selected_row_text"]
            readable = readable and bool(excerpt)
        else:
            # An entire selected asset can be read by id. A naked page or
            # bounding box cannot establish which words on that page were read.
            readable = readable and bool(aid)
        if excerpt is not None:
            readable = readable and len(excerpt) <= 1200
            if readable:
                target["excerpt"] = excerpt
        target.update(location_id=f"L{i}", readable=bool(readable))
        locations.append(target)
    current["locations"] = locations
    return current


def _unit_checks(raw, units, key, errors):
    """Require a bijection with server-assigned ids, including on retry."""
    expected = {u[key]: u for u in units}
    if not isinstance(raw, list):
        errors.append("missing_" + key)
        return []
    checks = []
    for item in raw:
        uid = item.get(key) if isinstance(item, dict) else None
        if not isinstance(uid, str) or uid not in expected:
            errors.append("unknown_or_duplicate_" + key)
            continue
        source = expected.pop(uid)
        relation, reason = item.get("relation"), item.get("reason")
        if (not isinstance(relation, str) or relation not in RELATIONS
                or not isinstance(reason, str) or not reason.strip()):
            errors.append("invalid_check_" + key)
            continue
        if key == "location_id" and relation in ("supports", "contradicts") and not source["readable"]:
            errors.append("unreadable_location_used")
        quote = item.get("quote")
        if key == "location_id" and quote is not None and (
                not isinstance(quote, str) or not quote.strip() or quote not in source.get("excerpt", "")):
            errors.append("location_quote_outside_selection")
        checks.append({**source, "relation": relation, "reason": reason.strip()})
    if expected:
        errors.append("missing_" + key)
    return checks


def _validate_units(row, current, evidence_checks, errors):
    if not current["assertions"]:
        errors.append("empty_claim")
    locations = _unit_checks(row.get("location_checks", []), current["locations"], "location_id", errors)
    raw = row.get("assertion_checks")
    assertions = _unit_checks(raw, current["assertions"], "assertion_id", errors)
    if errors:
        return {}, []
    by_location = {loc["location_id"]: loc["evidence_id"] for loc in locations}
    expected = set(current["evidence_ids"])
    bound_ids, bound_locations = set(), set()
    failures = []
    for item, check in zip(raw, assertions):
        eids, lids = item.get("evidence_ids"), item.get("location_ids", [])
        if any(not isinstance(ids, list) or any(not isinstance(i, str) or i not in known for i in ids)
               or len(set(ids)) != len(ids) for ids, known in ((eids, expected), (lids, by_location))):
            errors.append("invalid_assertion_references")
            continue
        if not all(by_location[i] in eids for i in lids):
            errors.append("location_evidence_mismatch")
        check.update(evidence_ids=eids, location_ids=lids)
        if check["relation"] == "supports":
            if not eids:
                errors.append("assertion_without_evidence")
            if (set(eids) & set(by_location.values())) - {by_location[i] for i in lids}:
                errors.append("assertion_without_selected_location")
            bound_ids.update(eids)
            bound_locations.update(lids)
        else:
            failures.append("子句 " + check["assertion_id"] + "：" + check["reason"][:160])
    for loc in locations:
        if loc["relation"] != "supports":
            failures.append("定位 " + loc["location_id"] + "：" + loc["reason"][:160])
    for check in evidence_checks:
        if check["relation"] != "supports":
            failures.append("引用未支撑正文：" + check["reason"][:160])
    if not failures and (bound_ids != expected or bound_locations != set(by_location)):
        failures.append("存在未关联到任何受支持子句的引用或定位。")
    return {"location_checks": locations, "assertion_checks": assertions}, failures


def scope_overreach(text):
    """Recognize explicit universal-absence wording, never arbitrary truth.

    A bounded corpus statement or an attributed experimental negative result
    remains for semantic review. The rule does not claim exhaustive NLP.
    """
    problems = []
    for sentence in re.split(r"[。；;\n]|因此|这说明|这表明|\btherefore\b|\bhence\b|(?<=[A-Za-z])\.(?=\s+[A-Z])", str(text), flags=re.I):
        # Remove a disclaimer before checking its substantive preceding clause.
        sentence = re.split(r"不能(?:据此)?(?:推断|说明|证明)|不(?:能|应)外推|does not (?:imply|prove)", sentence, flags=re.I)[0]
        if not sentence.strip():
            continue
        bounded = re.search(r"本次(?:检索|样本|语料|纳入|证据|研究)|当前(?:证据库|语料|检索集)|已纳入|这些(?:摘要|论文|文献)|所检索|本研究样本|(?:in|within|among) (?:the |our )?(?:retrieved|included|sampled|current corpus)", sentence, re.I)
        universal = re.search(r"(?:整个|全)?领域.{0,35}(?:尚无|不存在|从未|没有)|(?:尚无|不存在|没有任何).{0,55}(?:真实研究|真实文献|论文|研究)|(?:所有|任何|全部)(?:真实)?(?:研究|文献|论文).{0,30}(?:均未|没有|未提供|不存在)|真实(?:文献|研究)中.{0,30}(?:尚无|从未|不存在)|\b(?:no (?:published |real |prior )?(?:studies|study|papers|research)|never (?:been )?(?:studied|reported)|does not exist in (?:the )?(?:field|literature))\b", sentence, re.I)
        attributed = re.search(r"(?:作者|该论文|该研究|原文).{0,8}(?:报告|指出|认为)|(?:authors?|the study) (?:report|found)", sentence, re.I)
        experiment = re.search(r"该实验|此实验|该设置|该样本|(?:this|the) experiment", sentence, re.I)
        explicit_domain = re.search(r"领域.{0,20}(?:尚无|不存在|从未|没有)|所有真实(?:研究|文献|论文).{0,20}(?:均未|没有|未提供)", sentence)
        if universal and (not bounded or explicit_domain) and not (attributed and experiment):
            problems.append("domain_absence_from_sample")
    return list(dict.fromkeys(problems))


def validate_review_response(response, claims, materials):
    """Return accepted rows and per-claim violations; never accept partial IDs.

    Contract errors get one caller-controlled targeted retry. Scope violations
    are completed semantic failures (insufficient), rather than service errors.
    """
    known = {c["claim_id"]: c for c in claims}
    material_map = {m["evidence_id"]: m for m in materials}
    raw = response.get("results") if isinstance(response, dict) else None
    if not isinstance(raw, list):
        return [], {cid: ["results_not_list"] for cid in known}
    ids = [r.get("claim_id") for r in raw if isinstance(r, dict)]
    # Unknown output identities poison this response; never attach their facts
    # to a known claim by order. Duplicate known IDs invalidate only that row.
    foreign = any(not isinstance(r, dict) or not isinstance(r.get("claim_id"), str) or r["claim_id"] not in known for r in raw)
    counts = Counter(i for i in ids if isinstance(i, str))
    mapping = {r["claim_id"]: r for r in raw if isinstance(r, dict) and isinstance(r.get("claim_id"), str) and r["claim_id"] in known}
    accepted, violations = [], {}
    for cid, claim in known.items():
        errors, row = [], mapping.get(cid, {})
        if foreign:
            errors.append("foreign_claim_id")
        if counts.get(cid, 0) != 1:
            errors.append("missing_or_duplicate_claim_id")
        status, reason_code = row.get("status"), row.get("reason_code")
        if not isinstance(status, str) or status not in STATUSES or not isinstance(row.get("reason"), str) or not row["reason"].strip():
            errors.append("invalid_status_or_reason")
        if not isinstance(reason_code, str) or reason_code not in REASON_CODES:
            errors.append("missing_reason_code")
        expected = list(dict.fromkeys(claim.get("evidence_ids") or []))
        checks = row.get("evidence_checks")
        if not isinstance(checks, list):
            checks = []
            errors.append("missing_evidence_checks")
        check_ids = [c.get("evidence_id") for c in checks if isinstance(c, dict)]
        if (any(not isinstance(c, dict) for c in checks) or len(check_ids) != len(set(i for i in check_ids if isinstance(i, str)))
                or set(i for i in check_ids if isinstance(i, str)) != set(expected)):
            errors.append("evidence_check_identity_mismatch")
        for check in checks:
            if not isinstance(check, dict):
                continue
            eid, relation = check.get("evidence_id"), check.get("relation")
            material = material_map.get(eid) if isinstance(eid, str) else None
            if not material or eid not in expected:
                errors.append("unknown_evidence_id")
                continue
            available = material["availability"]["content_available"]
            if not isinstance(relation, str) or relation not in RELATIONS or not isinstance(check.get("reason"), str) or not check["reason"].strip():
                errors.append("invalid_evidence_check")
            elif relation == "unreadable" and available:
                errors.append("available_content_marked_unreadable")
            elif relation in {"supports", "contradicts"} and not available:
                errors.append("unavailable_content_used_as_support")
            # Optional extracts must be exact in the presented text/assets.
            quote = check.get("quote")
            visible = [material.get("text") or ""] + [str(a.get("content") or a.get("context_text") or "") for a in material.get("assets", [])]
            if quote is not None and (not isinstance(quote, str) or not quote.strip() or not any(quote in value for value in visible)):
                errors.append("review_quote_not_presented")
        readable = any(material_map.get(eid, {}).get("availability", {}).get("content_available") for eid in expected)
        if status == "supported" and (not expected or not any(c.get("relation") == "supports" for c in checks if isinstance(c, dict))):
            errors.append("supported_without_direct_evidence")
        if status == "supported" and any(c.get("relation") == "contradicts" for c in checks if isinstance(c, dict)):
            errors.append("supported_with_conflicting_evidence")
        if status == "contradicted" and not any(c.get("relation") == "contradicts" for c in checks if isinstance(c, dict)):
            errors.append("contradiction_without_evidence")
        if reason_code == "content_unavailable" and readable:
            errors.append("available_content_marked_missing")
        if isinstance(status, str) and status in {"supported", "contradicted"} and reason_code != "content_checked":
            errors.append("unchecked_verdict")
        details, unsupported = _validate_units(row, build_review_claim(claim, materials), checks, errors)
        if errors:
            violations[cid] = list(dict.fromkeys(errors))
            continue
        scope_errors = scope_overreach(claim.get("claim_text", ""))
        checked_row = {"claim_id": cid, "status": status, "reason": row["reason"].strip(),
                       "reason_code": reason_code, "evidence_checks": checks,
                       "review_contract_version": REVIEW_CONTRACT_VERSION, "scope_errors": scope_errors, **details}
        if status == "supported" and unsupported:
            # A real negative assessment is final for this round, not a schema
            # error to be re-prompted until it disappears.
            checked_row.update(status="insufficient", reason_code="partial_support",
                               reason="；".join(unsupported[:3]))
        if scope_errors and status == "supported":
            checked_row.update(status="insufficient", reason_code="scope_overreach",
                               reason="当前检索样本不能支持领域不存在或所有研究均无此结果的断言；请限定为本次已读材料的证据边界。")
        accepted.append(checked_row)
    return accepted, violations
