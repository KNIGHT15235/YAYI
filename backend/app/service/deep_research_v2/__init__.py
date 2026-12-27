"""DeepResearch V2：六角色 asyncio 研究流程、共享状态与阶段级恢复。"""

from .state import (
    ResearchState,
    ResearchPhase,
    Section,
    Fact,
    DataPoint,
    Chart,
    CriticFeedback,
    create_initial_state
)

from .graph import DeepResearchGraph, create_research_graph

from .agents import (
    ChiefArchitect,
    DeepScout,
    DataAnalyst,
    CodeWizard,
    CriticMaster,
    LeadWriter
)

__all__ = [
    # State
    'ResearchState',
    'ResearchPhase',
    'Section',
    'Fact',
    'DataPoint',
    'Chart',
    'CriticFeedback',
    'create_initial_state',

    # Graph
    'DeepResearchGraph',
    'create_research_graph',

    # Agents
    'ChiefArchitect',
    'DeepScout',
    'DataAnalyst',
    'CodeWizard',
    'CriticMaster',
    'LeadWriter',
]
