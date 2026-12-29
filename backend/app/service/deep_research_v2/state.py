
"""
DeepResearch V2.0 - 状态管理模块

六个角色共享研究状态，TypedDict 为阶段处理和检查点读写提供静态类型提示。
"""

from typing import TypedDict, List, Dict, Any, Optional, Literal
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class ResearchPhase(str, Enum):
    """研究阶段状态机"""
    INIT = "init"                    # 初始化
    PLANNING = "planning"            # 规划阶段
    RESEARCHING = "researching"      # 深度探索阶段
    ANALYZING = "analyzing"          # 数据分析阶段
    WRITING = "writing"              # 撰写阶段
    REVIEWING = "reviewing"          # 对抗审核阶段
    REVIEW_RETRY = "review_retry"    # 核验服务失败后的有界重试，不改写事实
    RE_RESEARCHING = "re_researching"  # 分析或审核请求补检
    REVISING = "revising"            # 基于现有证据与审核意见修订
    COMPLETED = "completed"          # 完成


@dataclass
class Section:
    """报告章节"""
    id: str
    title: str
    description: str
    section_type: Literal["qualitative", "quantitative", "mixed"]  # 定性/定量/混合
    status: Literal["pending", "researching", "drafted", "reviewed", "final"]
    content: str = ""
    sources: List[str] = field(default_factory=list)
    subsections: List['Section'] = field(default_factory=list)
    requires_data: bool = False
    requires_chart: bool = False


@dataclass
class Fact:
    """结构化事实"""
    id: str
    content: str
    source_url: str
    source_name: str
    source_type: Literal["official", "academic", "news", "report", "self_media"]  # 来源类型
    credibility_score: float  # 可信度评分 0-1
    extracted_at: datetime
    related_sections: List[str] = field(default_factory=list)  # 关联章节ID
    verified: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DataPoint:
    """数据点"""
    id: str
    name: str
    value: Any
    unit: str
    year: Optional[int]
    source: str
    confidence: float


@dataclass
class Chart:
    """图表配置"""
    id: str
    title: str
    chart_type: Literal["line", "bar", "pie", "scatter", "table", "heatmap"]
    data: Dict[str, Any]
    code: str  # 生成图表的Python代码
    image_path: Optional[str] = None
    section_id: Optional[str] = None


@dataclass
class CriticFeedback:
    """评论家反馈"""
    id: str
    target_section: str
    issue_type: Literal["missing_source", "logic_error", "bias", "hallucination", "outdated", "incomplete"]
    severity: Literal["critical", "major", "minor"]
    description: str
    suggestion: str
    resolved: bool = False


@dataclass
class AgentLog:
    """Agent执行日志"""
    timestamp: datetime
    agent: str
    action: str
    input_summary: str
    output_summary: str
    duration_ms: int
    tokens_used: int = 0


class ResearchState(TypedDict):
    """研究任务的共享数据，恢复时以 _next_step 指示下一待执行阶段。"""
    # 基础信息
    profile_id: str
    research_profile: Dict[str, Any]
    papers: List[Dict[str, Any]]
    evidence_ledger: Dict[str, Any]
    claims: List[Dict[str, Any]]
    science_sections: List[Dict[str, Any]]
    evidence_assessment: Dict[str, Any]
    analysis_search_round: int
    supplementary_origin: Optional[str]
    return_phase: str
    claim_verification: Dict[str, Any]
    revision_log: List[Dict[str, Any]]  # Version-bound before/after evidence and full recheck
    omitted_revision_count: int
    review_contract_audit: List[Dict[str, Any]] # Bounded actual reviewer-input/contract attempt summaries
    manual_review_request: Dict[str, Any]     # Frozen edit baselines; application and verification are independent
    corpus_statistics: Dict[str, Any]
    citation_errors: List[Dict[str, Any]]
    literature_errors: List[Dict[str, Any]]
    science_retrieval: Dict[str, Any]        # 科研递归队列/来源线索/已访查询及持久化预算
    review_search_tasks: List[Dict[str, Any]] # Review 授权的具体缺证任务
    research_tasks: List[Dict[str, Any]]     # Planner: section/question/query contracts
    retrieval_evidence_links: Dict[str, Any] # Acquired evidence -> retrieval task provenance
    writing_brief: Dict[str, Any]
    comparison_rows: List[Dict[str, Any]]
    writing_selection: List[Dict[str, Any]]  # Optional representative-paper subset
    section_evidence_packets: Dict[str, Any] # Analysis-approved chapter evidence packets
    writer_material_ids: Dict[str, List[str]]  # What the initial section prompts actually received
    analysis_search_history: List[Dict[str, Any]]
    skipped_analysis_searches: List[Dict[str, str]]
    analysis_decision: str                  # pending/pass/retrieve/degraded/stop
    analysis_semantic_status: str           # not_needed/confirmed/unconfirmed
    analysis_continuation: str              # writing/revising after analysis succeeds
    active_retrieval_tasks: List[Dict[str, Any]]
    review_candidate_gaps: Dict[str, Any]
    review_repair_actions: List[Dict[str, Any]]
    review_revision_requests: List[str]
    review_addition_targets: List[Dict[str, str]]  # Confirmed coverage gaps bound to existing draft sections
    repair_analysis_history: List[str]
    reanalysis_claim_ids: List[str]         # 冲突复核待分析的声明
    decision_trace: List[Dict[str, Any]]   # 各阶段的决策、原因和迭代轮次
    node_timings: List[Dict[str, Any]]
    review_retry_count: int
    review_retry_fingerprint: str  # Valid only for an interrupted, unchanged semantic pass
    outcome: str                           # Execution outcome is not a quality verdict
    research_outcome: str                  # Backward-compatible outcome alias
    review_verdict: str
    stop_reason: Optional[str]
    query: str                              # 用户原始问题
    session_id: str                         # 会话ID
    phase: str                              # 当前阶段
    _next_step: str                         # 首次保存后可用，旧检查点可由 phase 推断
    iteration: int                          # 当前迭代轮次
    max_iterations: int                     # 最大迭代次数

    # 搜索模式配置
    search_web: bool                        # 是否启用网络搜索
    search_local: bool                      # 是否启用本地知识库搜索
    kb_name: Optional[str]                  # 当前显示名，允许改名
    knowledge_base_id: Optional[str]        # 恢复时校验的原始知识库身份

    # 规划输出
    outline: List[Dict[str, Any]]           # 动态大纲 (Section序列化)
    mind_map: Dict[str, Any]                # 知识图谱/思维导图
    key_entities: List[str]                 # 关键实体
    research_questions: List[str]           # 待研究的子问题
    hypotheses: List[Dict[str, Any]]        # 研究假设（假设驱动研究）
    knowledge_graph: Dict[str, Any]         # 知识图谱 {nodes: [], edges: []}

    # 知识库
    facts: List[Dict[str, Any]]             # 结构化事实库
    data_points: List[Dict[str, Any]]       # 数据点
    raw_sources: List[Dict[str, Any]]       # 原始来源（网页内容）

    # 分析输出
    charts: List[Dict[str, Any]]            # 生成的图表
    visualization_plan: Dict[str, Any]     # 模型选择的展示方案或明确记录的模板降级
    code_executions: List[Dict[str, Any]]   # 代码执行记录
    insights: List[str]                     # 数据洞察

    # 写作输出
    draft_sections: Dict[str, str]          # 章节草稿 {section_id: content}
    final_report: str                       # 最终报告
    references: List[Dict[str, Any]]        # 参考文献

    # 审核反馈
    critic_feedback: List[Dict[str, Any]]   # 评论家反馈
    unresolved_issues: int                  # 未解决问题数
    quality_score: Optional[float]          # 质量评分；审核未完成时为 None
    quality_dimensions: Dict[str, float]    # 已验证的五维评分
    quality_review_status: str              # pending / confirmed / unconfirmed
    quality_review_note: str                # 审核状态的用户说明
    pending_search_queries: List[str]       # 待执行的补充搜索查询（审核后需要补充的）

    # 元数据
    logs: List[Dict[str, Any]]              # 执行日志
    errors: List[str]                       # 错误记录
    messages: List[Dict[str, Any]]          # Agent间消息（用于流式输出）


def checkpoint_matches_session(state, session_id: str) -> bool:
    """Legacy snapshots may omit the session ID inside the authenticated row."""
    return (bool(session_id) and isinstance(state, dict)
            and bool(state.get("_next_step") or state.get("phase"))
            and state.get("session_id", session_id) == session_id)


def create_initial_state(
    query: str,
    session_id: str,
    search_web: bool = True,
    search_local: bool = False
) -> ResearchState:
    """创建初始状态

    Args:
        query: 用户查询
        session_id: 会话ID
        search_web: 是否启用网络搜索（默认True）
        search_local: 是否启用本地知识库搜索（默认False）
    """
    return ResearchState(
        query=query,
        session_id=session_id,
        phase=ResearchPhase.INIT.value,
        iteration=0,
        max_iterations=3,
        search_web=search_web,
        search_local=search_local,
        outline=[],
        mind_map={},
        key_entities=[],
        research_questions=[],
        hypotheses=[],  # 假设驱动研究
        knowledge_graph={"nodes": [], "edges": []},  # 知识图谱
        facts=[],
        data_points=[],
        raw_sources=[],
        charts=[],
        code_executions=[],
        insights=[],
        draft_sections={},
        final_report="",
        references=[],
        critic_feedback=[],
        unresolved_issues=0,
        quality_score=0.0,
        quality_dimensions={},
        quality_review_status="pending",
        quality_review_note="",
        pending_search_queries=[],
        research_tasks=[],
        retrieval_evidence_links={},
        section_evidence_packets={}, writer_material_ids={},
        analysis_search_history=[],
        analysis_decision="pending",
        decision_trace=[],
        node_timings=[],
        review_retry_count=0,
        outcome="pending",
        research_outcome="pending",
        review_verdict="not_reviewed",
        stop_reason=None,
        logs=[],
        errors=[],
        messages=[]
    )


def section_to_dict(section: Section) -> Dict[str, Any]:
    """Section 序列化"""
    return {
        "id": section.id,
        "title": section.title,
        "description": section.description,
        "section_type": section.section_type,
        "status": section.status,
        "content": section.content,
        "sources": section.sources,
        "subsections": [section_to_dict(s) for s in section.subsections],
        "requires_data": section.requires_data,
        "requires_chart": section.requires_chart
    }


def fact_to_dict(fact: Fact) -> Dict[str, Any]:
    """Fact 序列化"""
    return {
        "id": fact.id,
        "content": fact.content,
        "source_url": fact.source_url,
        "source_name": fact.source_name,
        "source_type": fact.source_type,
        "credibility_score": fact.credibility_score,
        "extracted_at": fact.extracted_at.isoformat(),
        "related_sections": fact.related_sections,
        "verified": fact.verified,
        "metadata": fact.metadata
    }
