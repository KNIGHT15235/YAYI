"""Deterministic offline replay of the actual YAYI graph with synthetic sources.

Only this audit fixture supplies model replies and local documents. No demo
branch, answer key or authentication exception is installed in the service.
"""
import json
import logging
from copy import deepcopy
from unittest.mock import patch

from config.research_profiles import get_research_profile
from service.deep_research_v2.graph import DeepResearchGraph
from service.deep_research_v2.science_roles import (
    analyze_science, plan_science, review_science, scout_science, visualize_science, write_science,
)
from service.deep_research_v2.state import create_initial_state

QUERY = ("请写《光学遥感建筑物变化检测综述》，只查所选文献库，最多3章：方法演进、实验对照、跨区边界。"
         "比较两种方法在测试集 X 的准确率，核对跨地区实验记录，并说明现有结论能否推广。")
HEADINGS = ["方法演进", "实验对照", "跨区边界"]
QUESTIONS = ["两条技术路线分别怎样提取变化？", "同一划分下的准确率差距有多大？", "结果能否外推到其他地区？"]
SEARCHES = ["建筑物变化检测 孪生网络 Transformer", "测试集 X 统一划分 准确率", "跨地区验证 实验设置"]
GAP = {"kind": "topic_coverage", "description": "尚缺另一地区的验证记录，无法判断跨地区表现。",
       "section_id": "sec_3", "user_requirement_quote": "核对跨地区实验记录",
       "search_queries": ["独立地区 迁移评估 实验日志"]}

# Original teaching examples, independent of the real articles on the user's machine.
SOURCES = {
    "base": (2021, "双时相影像的孪生卷积基线", 3, [
        "基线使用共享权重的孪生卷积网络，在双时相光学影像中分别提取建筑物特征。",
        "两个时间点的局部特征相减后送入解码器，产生建筑物变化掩膜。",
        "实验设置为甲地区的测试集 X，采用固定的影像对划分。阴影和配准误差可能产生伪变化。"]),
    "trial": (2024, "注意力融合与统一划分对照实验", 6, [
        "新方法用 Transformer 的注意力机制关联不同时相的远距离特征，以补充局部差分信息。",
        "表 2 使用甲地区同一测试集 X、同一影像对划分与同一准确率定义，对两个方法进行比较。",
        "表 2 · 基线方法｜测试集 X｜准确率 80%。",
        "表 2 · 新方法｜测试集 X｜准确率 84%。",
        "本表只报告甲地区结果，不能据此推断其他地区表现。"]),
    "transfer": (2025, "跨地区迁移验证记录", 9, [
        "跨地区实验记录只包含从甲地区迁移到乙地区的一次外部验证，未覆盖其他地区。",
        "乙地区的独立影像对采用不同采集季节，测试集与甲地区的 X 不同。",
        "两种方法在乙地区的准确率相同，甲地区的差距没有在这次迁移验证中重现。",
        "研究建议在相同标注标准下扩大跨地区测试，并单独报告季节变化带来的影响。"]),
}
WRONG_LOCATION = "新方法在测试集 X 上的准确率为 84%。"
OVERREACH = "在甲地区观察到的优势可以推广到所有地区。"
SCOPED = "在乙地区的独立验证中两种方法准确率相同，甲地区的优势未在这次验证中重现。"
LIMITED = "现有对照仅覆盖甲地区，其他地区是否保持相同差距仍需验证。"


def _read(prompt, prefix):
    return json.JSONDecoder().raw_decode(prompt.rsplit(prefix, 1)[1])[0]


def _source(key):
    year, title, page, lines = SOURCES[key]
    return {"title": title, "document_id": "fixture-" + key, "document_version": 1,
            "chunk_id": "page-" + str(page), "knowledge_base_id": "synthetic-remote-sensing",
            "locator": {"page": page}, "provider": "合成教学材料", "year": year,
            "content": "\n".join(lines), "url": "#fixture-" + key}


def _materials(prompt):
    return {m["document_id"].removeprefix("fixture-"): m for m in _read(prompt, "\n证据：")}


def _qid(source, line):
    # Writer may receive prioritized candidates in a different order than Analyst.
    key = source["document_id"].removeprefix("fixture-")
    literal = SOURCES[key][3][line]
    return next(q["quote_id"] for q in source["quote_candidates"] if q["quote"] == literal)


def _paragraph(sources, text, *citations):
    links = [{"evidence_id": sources[k]["evidence_id"], "quote_id": _qid(sources[k], i)} for k, i in citations]
    return {"text": text, "evidence_ids": list(dict.fromkeys(item["evidence_id"] for item in links)),
            "evidence_links": links}


def _analysis(sources):
    def select(*keys):
        return [sources[k]["evidence_id"] for k in keys if k in sources]
    complete = "transfer" in sources
    assignments = [select("base", "trial"), select("trial"), select("transfer", "trial")]
    cards = {"base": {"method": 0, "setting": 2}, "trial": {"method": 0, "setting": 1, "result": 3, "limitation": 4},
             "transfer": {"setting": 1, "result": 2, "limitation": 0}}
    return {"critical_gaps": [] if complete else [GAP], "limitations": [
        "跨地区证据只涉及一次外部验证，不能代表全部地区。" if complete else "仅取得甲地区的实验记录。"],
        "section_evidence": [{"section_id": f"sec_{i}", "evidence_ids": ids,
                              "coverage": "partial" if i == 3 and not complete else "sufficient",
                              "reason": ["可对照局部差分和远距离关联。", "两行结果使用同一测试划分和同一指标。",
                                         "取得乙地区验证记录。" if complete else GAP["description"]][i-1]}
                             for i, ids in enumerate(assignments, 1)],
        "comparisons": [{"evidence_id": s["evidence_id"], **{field: _qid(s, n) for field, n in cards[k].items()}}
                        for k, s in sources.items()]}


def _draft(section, sources):
    def para(text, *links):
        return _paragraph(sources, text, *links)
    if section == "sec_1":
        return [para("孪生卷积基线用共享权重提取双时相特征，通过局部差分得到建筑物变化掩膜。",
                     ("base", 0), ("base", 1)),
                para("新方法通过 Transformer 注意力关联远距离特征，补充局部差分信息。", ("trial", 0))]
    if section == "sec_2":
        return [para(WRONG_LOCATION, ("trial", 2)),  # valid pointer, wrong row
                para("同一划分下基线为 80%，新方法为 84%，两者相差 4 个百分点。",
                     ("trial", 1), ("trial", 2), ("trial", 3))]
    return [para(OVERREACH, ("trial", 4)),
            para("后续可统一标注标准并扩大跨地区验证，单独考察季节变化的影响。", ("transfer", 3))
            if "transfer" in sources else para("本次材料只列出甲地区的对照结果。", ("trial", 4))]


def _revision(prompt):
    sources = {m["document_id"].removeprefix("fixture-"): m for m in _read(prompt, "\n可用证据：")}
    actions = {item["claim_id"]: item for item in _read(prompt, "\n修订建议：")}
    edits = []
    for row in _read(prompt, "\n问题："):
        cid = row["claim_id"]
        if row["claim_text"] == WRONG_LOCATION:
            # Writer can only choose an actual visible match returned by the repair module.
            match = next(c for c in actions[cid]["candidates"] if c["quote_id"] == _qid(sources["trial"], 3))
            item = {"text": WRONG_LOCATION, "evidence_ids": [match["evidence_id"]],
                    "evidence_links": [{k: match[k] for k in ("quote_id", "evidence_id")}]}
        elif row["claim_text"] == OVERREACH:
            item = (_paragraph(sources, SCOPED, ("transfer", 2)) if "transfer" in sources else
                    _paragraph(sources, LIMITED, ("trial", 4)))
        else:
            continue
        edits.append({"claim_id": cid, **item})
    return {"revisions": edits}


def _verdict(row):
    locations = row["locations"]
    wrong = row["claim_text"] == WRONG_LOCATION and any("基线方法" in loc.get("excerpt", "") for loc in locations)
    beyond = row["claim_text"] == OVERREACH
    reason = ("正文讨论新方法，选中的却是基线 80% 这一行。" if wrong else
              "甲地区的表格没有覆盖所有地区，结论超出实验范围。" if beyond else
              "新方法对应行明确记录测试集 X 的准确率为 84%。" if row["claim_text"] == WRONG_LOCATION else
              "乙地区记录支持限定后的结论。" if row["claim_text"] == SCOPED else "所选摘录覆盖本句的条件与表述。")
    # For a wrong row the model returns a positive aggregate and a negative
    # location. The server contract must downgrade it, independently of the model.
    relation = "insufficient" if beyond else "supports"
    return {"claim_id": row["claim_id"], "status": "insufficient" if beyond else "supported",
            "reason": reason, "reason_code": "content_checked",
            "evidence_checks": [{"evidence_id": eid, "relation": relation,
                                 "reason": "同一原文片段包含两行。" if wrong else reason} for eid in row["evidence_ids"]],
            "location_checks": [{"location_id": loc["location_id"], "relation": "insufficient" if wrong else relation,
                                 "reason": reason} for loc in locations],
            "assertion_checks": [{"assertion_id": unit["assertion_id"], "relation": relation, "reason": reason,
                                  "evidence_ids": row["evidence_ids"], "location_ids": [x["location_id"] for x in locations]}
                                 for unit in row["assertions"]]}


class FixtureAgent:
    def __init__(self, name, fn, scenario):
        self.name, self.fn, self.scenario = name, fn, scenario
        self.logger = logging.getLogger(name)
        self.model = "scripted"
        self.parse_json_response = json.loads

    async def process(self, state):
        return await self.fn(self, state)

    def add_message(self, state, kind, content):
        state["_message_queue"].put_nowait({"type": kind, "content": deepcopy(content)})

    async def _execute_local_search(self, query, **kwargs):
        ids = {SEARCHES[0]: ["base", "trial"], SEARCHES[1]: ["trial"], SEARCHES[2]: ["trial"],
               GAP["search_queries"][0]: [] if self.scenario == "gap" else ["transfer"]}
        return [_source(key) for key in ids[query]]

    async def call_llm(self, *, user_prompt, stage=None, **kwargs):
        try:
            return json.dumps(self._reply(user_prompt, stage), ensure_ascii=False)
        except Exception:
            self.logger.exception("Scripted %s response did not match the application prompt", self.name)
            raise

    def _reply(self, prompt, stage):
        if self.name == "Planner":
            return {"sections": [{"title": title, "description": QUESTIONS[i], "search_queries": [SEARCHES[i]]}
                                 for i, title in enumerate(HEADINGS)]}
        if self.name == "Analyst":
            return _analysis(_materials(prompt))
        if self.name == "Visualizer":
            return {"charts": [{"id": row["id"], "type": "bar", "orientation": "horizontal"}
                               for row in _read(prompt, "\n统计数据与口径：")]}
        if self.name == "Writer":
            if stage == "revision":
                return _revision(prompt)
            return {"paragraphs": _draft(_read(prompt, "\n章节任务：")["id"], _materials(prompt))}
        if prompt.startswith("逐条审核"):
            if self.scenario == "unavailable":
                return {"results": []}  # invalid even on the bounded schema retry
            return {"results": [_verdict(row) for row in _read(prompt, "\n段落：")]}
        if prompt.startswith("执行 Review"):
            return {"critical_gaps": [GAP] if self.scenario == "gap" else [], "search_tasks": []}
        raise AssertionError("Unexpected fixture model call")


class InterviewGraph(DeepResearchGraph):
    """Use the service's execution loop, with an in-memory snapshot sink."""
    def __init__(self, scenario):
        self.architect = FixtureAgent("Planner", plan_science, scenario)
        self.scout = FixtureAgent("Retriever", scout_science, scenario)
        self.data_analyst = FixtureAgent("Analyst", analyze_science, scenario)
        self.wizard = FixtureAgent("Visualizer", visualize_science, scenario)
        self.writer = FixtureAgent("Writer", write_science, scenario)
        self.critic = FixtureAgent("Reviewer", review_science, scenario)
        self.checkpoint_service = None
        self.checkpoints = []

    def _save_checkpoint(self, state, user_id=None, ui_state=None):
        self.checkpoints.append(json.loads(json.dumps(ui_state, ensure_ascii=False)))
        return True


async def replay(scenario, *, max_iterations=1):
    if scenario not in {"repaired", "gap", "unavailable"}:
        raise ValueError("Unknown scenario")
    graph = InterviewGraph(scenario)
    state = create_initial_state(QUERY, "offline-" + scenario, search_local=True, search_web=False)
    state.update(research_profile=get_research_profile("remote_sensing"), kb_name="遥感教学库",
                 knowledge_base_id="synthetic-remote-sensing", max_iterations=max_iterations)
    decisions, phases = [], []
    with patch("service.deep_research_v2.graph.is_research_cancelled", return_value=False):
        async for event in graph._run_simplified(state):
            if event["type"] == "error":
                raise RuntimeError(event["content"])
            if event["type"] == "phase":
                phases.append(event["phase"])
            if event["type"] == "claim_verification":
                decisions.append({key: event["content"][key] for key in
                                  ("total", "checked", "supported", "insufficient", "unverified")})
    if event["type"] != "research_complete" or state["errors"]:
        raise RuntimeError(f"Incomplete replay: {state['errors']!r}")
    if event["research_brief"] != graph.checkpoints[-1]["research_brief"]:
        raise AssertionError("Checkpoint and final event diverged")
    return {"scenario": scenario, "reviews": decisions, "phases": phases,
            **{key: event[key] for key in ("outcome", "review_verdict", "stop_reason", "final_report", "papers",
                                           "evidence_ledger", "research_brief", "claims", "claim_verification",
                                           "evidence_assessment", "quality_review_note")}}
