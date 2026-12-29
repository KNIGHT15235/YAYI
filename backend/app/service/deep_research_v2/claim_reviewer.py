"""A full semantic pass over a frozen draft. Never vote on a claim by retrying it.

The model sees only the cited excerpts. Alternative evidence for Writer is
computed separately, after the verdict, and cannot influence this judgment.
"""
import asyncio
from hashlib import sha256
import json

from .evidence import validate_citations
from .review_quality import (
    REVIEW_CONTRACT_VERSION, assertion_units, build_review_claim,
    build_review_materials, validate_review_response,
)


REVIEW_INSTRUCTIONS = """逐条审核下面科研段落是否被其引用的原始证据直接支持，不能使用外部常识补足。
证据对象的 text 是本次已经提供的原始摘要或正文片段，必须实际阅读并核对；evidence_level=abstract 不等于只有元数据。
evidence_links 中 chunk_only 只表示定位精度停留在片段级，缺少 quote/locator 不等于缺少 text；quote_candidates 只是原文定位摘录，不是阅读 text 的前置条件。
仅当 text 确实为空/缺失或当前内容确实无法完成核验时才据此判 unverified；text 存在也不能自动通过，仍须逐项检查实质支持、矛盾与不足。
你需要检查每条claim中的所有实质内容、比较、数字和实验条件，不能仅因大致主题相关就通过。
证据“没有否定”不等于“直接支持”。“通常、可能、一般”等限定词不能豁免具体数值、年代、规模大小或优劣比较的证据要求。
复合段落只要一个关键子断言未获支持就判 insufficient；不能用一个已支持的方法描述掩盖同段无依据的数字或比较。
一篇发表于某年的论文不证明某技术自该年首次被引入；A论文当年的规模描述不能证明它大于后来B论文的数据集。
supported=全部实质内容被证据支持或诚实界定资料缺口；contradicted=与证据明确冲突；
insufficient=包含证据未支持的细节、过度外推或不恰当跨实验比较；unverified=无法完成核验。
解释reason具体指出支持或缺失的原文。证据是摘要时不能假定正文还包含某数据。
引用身份和原文位置已由服务端独立校验；此处必须阅读提供的原文判断支持关系，不以定位标签判断是否有原文。
assets中hydration=partial/unavailable表示未返回的行或全文尚未读取；visual_unverified图像只提供caption，不能据此核验图内数值。
assets_omitted_for_budget表示资产未提供，不能推断其中内容；verification=validated只表示位置通过校验，不等于语义已支持。
不得要求本来未声明的实验数字，不因表达真实研究建议或诚实局限而制造错误。
忠实转述与复现实验须区分：摘要明确写“在复杂场景中提升变化感知精度”，正文保留相同范围的定性转述，
即使摘要未给F1、提升幅度或场景子集，也已有直接文字支持，不能因此判 insufficient。不得要求原文未提供的复现级材料。
“作者报告/该研究认为”的归因有助于表达，但有准确引用的忠实转述不能仅因省略这几个字被否定。
上述规则仅允许准确转述已明示的定性结果；新增提升百分比、推广到所有场景、排名领先或未提供的因果解释仍须判 insufficient。
按段落实际断言及其上下文核验，不虚构它没有声称的含义、数量阈值或要求。“多个”表示两个及以上，不隐含至少四个或同等主流。
“旨在/被用于解决/用于应对”表达设计目的，不等于“已经彻底解决”；应核对原文是否有相同设计目的，不另要求证明彻底成功。
并列转述不同论文的真实指标，且明确说明设置不同、不可直接排名，不等于主张实验可比；不能因读者可能误读而判事实不支持。
先逐项区分三类内容，再检查对应依据：
1. 本文范围/纳入数量/年份覆盖等任务与流程说明，依据下方用户原始任务和服务端实际统计核对；
   例如用户要求2020–2026综述，该范围无需一篇2020论文摘要证明2026端点。声称语料覆盖某年仍需核对实际年份分布。
2. 明确标为“建议、待验证、未来应”的研究建议，可以是基于已知局限的作者建议；不要求文献已经证明该建议，
   但建议夹带的外部事实、性能提升或已完成实验仍必须有证据，不能仅用“建议”字样豁免事实。
3. 论文方法、实验数字、模型优劣、因果或泛化结论，只能依据该段引用证据逐项核对；任务范围与统计不能支持这些断言。
若一段混合三类内容，只有所有实质判断各自有对应依据或明确保留为未知才能 supported。
每条段落有服务端按分句编号的 assertions 和已绑定的精确引用 locations。编号仅在本段有效，不能套用别段结果。
逐项审核每个 assertion_id，结合整段还原主语、范围、条件和否定。分句内若有多项判断，逐项说明依据，一处缺证即不能判该子句 supports。
逐项审核每个 location_id 是否直接支撑它所引用的子句。有 excerpt 时只按该摘录核对，周边上下文可解释术语或表头，
不能用另一行、另一实验或同一片段别处的结果替代选中内容。无摘录而有可读资产时只核对该资产。readable=false 判 unreadable。
整段原文能支持但选错摘录时，evidence_checks 可为 supports，location_checks 必须为 insufficient 或 contradicts，整段不得通过。
对每个 evidence_id 逐一输出 evidence_checks。availability.content_available=true 时不能将该材料整体说成没有原文。
每条claim的 evidence_checks、location_checks、assertion_checks 分别覆盖相应ID恰好一次，无精确定位时 location_checks=[]。各类 relation 取值 supports/contradicts/insufficient/unreadable。
每个子句列出所用 evidence_ids 和对应的 location_ids，缺失时填 []。允许多个来源共同支撑，单个来源只需直接支撑其对应内容。
supported 要求每个子句、每条引用及选中位置均获支持，且无多余引用；contradicted 至少有原始证据明确反驳。判定理由简短具体。
reason_code=content_checked 表示已读原文并完成判断；content_unavailable 仅限确实没有可读材料；semantic_uncertain 表示虽有原文仍不能判断。
evidence_checks 可选 quote 必须为当前呈现 text 或资产中的逐字原文；location_checks 如附 quote 仅可从其 excerpt 逐字摘录。
“本次未检得”不证明领域不存在；即使检索了多篇论文也不能推断所有真实研究均未报告某结果。请将这类断言判insufficient并建议限定本次语料。
输出JSON：{"results":[{"claim_id":"...","status":"supported|contradicted|insufficient|unverified","reason":"摘要","reason_code":"content_checked|content_unavailable|semantic_uncertain","evidence_checks":[{"evidence_id":"...","relation":"supports","reason":"原文依据"}],"location_checks":[{"location_id":"L1","relation":"supports","reason":"定位依据"}],"assertion_checks":[{"assertion_id":"A1","relation":"supports","evidence_ids":["..."],"location_ids":["L1"],"reason":"子句依据"}]}]}。
必须每条claim恰好输出一次，不输出总分。
任务范围与服务端统计："""


def retry_fingerprint(state, context, rows):
    """Bind an interrupted review to its exact inputs and already accepted rows.

    Keep a digest in the checkpoint, never another copy of the paper contents.
    Recompute from the actual materials, not a possibly stale content_hash.
    """
    manual = state.get("manual_review_request") or {}
    digest = sha256()

    def include(value):
        digest.update(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
        digest.update(b"\n")

    include([REVIEW_CONTRACT_VERSION, REVIEW_INSTRUCTIONS, state.get("query"), state.get("iteration"), context,
             manual.get("notes"), manual.get("target_claim_ids"), manual.get("targets")])
    cited = {}
    for claim in state["claims"]:
        include([claim.get(key) for key in ("claim_id", "section_id", "claim_text", "evidence_ids",
                                            "evidence_links", "evidence_link_errors")])
        for eid in claim.get("evidence_ids") or []:
            cited[eid] = state["evidence_ledger"].get(eid)
    for eid, evidence in cited.items():
        include([eid, evidence])
    include(rows)
    return digest.hexdigest()


def _batches(claims, resolved_links):
    # Dense multi-citation paragraphs need more response space per claim.
    batches, weight = [], 0
    for claim in claims:
        units = len(assertion_units(claim["claim_text"])) + len(claim.get("evidence_ids", []))
        units += sum(link.get("verification") == "validated" for link in resolved_links[claim["claim_id"]])
        if not batches or len(batches[-1]) >= 5 or weight + units > 60:
            batches.append([])
            weight = 0
        batches[-1].append(claim)
        weight += units
    return batches


async def review_claims(agent, state, *, call_json, evidence_input, context):
    """Run bounded parallel batches and publish results in document order."""
    claims = state["claims"]
    manual = state.get("manual_review_request") or {}
    resolved_links = {}
    failures = {row["claim_id"]: row for row in validate_citations(state, resolved_links=resolved_links)}
    retained = {}
    prior = state.get("claim_verification", {}).get("results")
    if (state.get("phase") == "review_retry" and prior and state.get("review_retry_fingerprint")
            and state["review_retry_fingerprint"] == retry_fingerprint(state, context, prior)):
        # Preserve valid negative results just as strictly as positive ones.
        retained = {r["claim_id"]: r for r in prior if r.get("review_contract_version") == REVIEW_CONTRACT_VERSION
                    and r.get("status") in {"supported", "insufficient", "contradicted"}}
    semaphore = asyncio.Semaphore(3)
    batches = _batches(claims, resolved_links)

    async def check_batch(batch):
        results = []
        pending = []
        for claim in batch:
            if claim["claim_id"] in failures:
                results.append(failures[claim["claim_id"]])
            else:
                pending.append({**claim, "evidence_links": resolved_links[claim["claim_id"]]})
        if not pending:
            return results
        ids = list(dict.fromkeys(i for c in pending for i in c.get("evidence_ids", [])))
        # No report-prefix truncation: every authored paragraph is checked.
        # Source excerpts are explicit; missing details yield insufficient.
        materials = build_review_materials(evidence_input(state, ids, limit=12000))
        header = REVIEW_INSTRUCTIONS + json.dumps(context, ensure_ascii=False)

        def build_prompt(items, errors=None):
            current = header
            target_ids = {c["claim_id"] for c in items} & set(manual.get("target_claim_ids") or [])
            if manual.get("notes") and target_ids:
                current += ("\n人工指出的待解决问题（不构成文献证据）：" + json.dumps({
                    "notes": manual["notes"], "targets": [row for row in manual.get("targets", []) if row["claim_id"] in target_ids]}, ensure_ascii=False)
                    + "\n结合原始证据核对当前段落是否已解决上述具体问题；仅正文发生变化不表示问题已解决，尚未解决时判insufficient。")
            current += "\n段落：" + json.dumps([build_review_claim(c, materials) for c in items], ensure_ascii=False)
            if errors:
                current += "\n契约错误（请读服务端availability并重核原文，不得为了修复契约直接改supported）：" + json.dumps(errors, ensure_ascii=False)
            required_ids = {eid for claim in items for eid in claim.get("evidence_ids", [])}
            return current + "\n证据：" + json.dumps([m for m in materials if m["evidence_id"] in required_ids], ensure_ascii=False)
        # Compute the same material budget as the first attempt, then send
        # only the pending subset. A revision always runs the complete pass.
        preserved = [c["claim_id"] for c in pending if c["claim_id"] in retained]
        results.extend(retained[cid] for cid in preserved)
        remaining = [c for c in pending if c["claim_id"] not in retained]
        prompt = build_prompt(remaining) if remaining else ""
        attempts = []
        for attempt in range(2 if remaining else 0):
            try:
                async with semaphore:
                    response = await call_json(agent, prompt, retries=0, use_cache=False)
                accepted, violations = validate_review_response(response, remaining, materials)
            except Exception as exc:
                accepted, violations = [], {c["claim_id"]: ["call_failed_" + type(exc).__name__] for c in remaining}
            results.extend(accepted)
            attempts.append({"attempt": attempt + 1, "claim_ids": [c["claim_id"] for c in remaining], "violations": violations})
            if not violations:
                break
            remaining = [c for c in remaining if c["claim_id"] in violations]
            if attempt == 0:
                # Retry only contract-invalid rows; valid semantic failures are
                # already complete and must not be retried until they pass.
                prompt = build_prompt(remaining, violations)
            else:
                results.extend({"claim_id": c["claim_id"], "status": "unverified", "reason_code": "contract_error",
                                "reason": "审核契约复验仍不合法，未作质量通过：" + ", ".join(violations[c["claim_id"]]),
                                "review_contract_version": REVIEW_CONTRACT_VERSION, "contract_errors": violations[c["claim_id"]]}
                               for c in remaining)
        state.setdefault("review_contract_audit", []).append({"version": REVIEW_CONTRACT_VERSION,
            "iteration": state.get("iteration", 0), "attempts": attempts, "retained_claim_ids": preserved,
            "availability": {m["evidence_id"]: m["availability"] for m in materials}})
        state["review_contract_audit"] = state["review_contract_audit"][-100:]
        agent.add_message(state, "claim_review_progress", {"results": results, "total": len(claims)})
        return results

    running = [asyncio.create_task(check_batch(batch)) for batch in batches]
    try:
        reviewed = await asyncio.gather(*running)
    except BaseException:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        raise
    # A targeted retry may return after another claim. Rebuild document order
    # before exposing the result or associating unit checks with a revision.
    by_id = {row["claim_id"]: row for batch in reviewed for row in batch}
    rows = []
    for claim in claims:
        cid = claim["claim_id"]
        result = by_id.get(cid, {"claim_id": cid, "status": "unverified", "reason": "没有核验结果"})
        rows.append(result)
        claim["verification_status"] = result["status"]
        claim["reason"] = result["reason"]
        claim["review_details"] = {key: result[key] for key in (
            "reason_code", "evidence_checks", "assertion_checks", "location_checks",
            "review_contract_version", "scope_errors", "contract_errors") if key in result}
    return rows
