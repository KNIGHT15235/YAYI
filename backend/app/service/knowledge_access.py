"""Authorize access to the existing name-based knowledge collections."""
from uuid import UUID

from fastapi import HTTPException
from models.knowledge import KnowledgeBase
from service.milvus_service import normalize_collection_name


def collection_for_name(name: str) -> str:
    return normalize_collection_name(f"kb_{name}".lower().replace(" ", "_"))


def ensure_collection_is_exclusive(db, kb, name=None):
    collection = collection_for_name(name if name is not None else kb.name)
    others = db.query(KnowledgeBase).filter(KnowledgeBase.id != kb.id).all()
    if any(collection_for_name(other.name) == collection for other in others):
        raise HTTPException(409, "该名称对应的向量集合与其他知识库冲突，请使用唯一名称")


def _owned_knowledge_base(db, user_id, identity):
    try:
        owner = UUID(str(user_id))
    except (ValueError, TypeError):
        raise HTTPException(401, "请先登录")
    kb = db.query(KnowledgeBase).filter(KnowledgeBase.user_id == owner, identity).first()
    if kb is None:
        raise HTTPException(404, "知识库不存在")
    ensure_collection_is_exclusive(db, kb)
    return kb


def resolve_owned_knowledge_base(db, user_id, kb_name):
    """Resolve an initial selection or a live retrieval under the current owner."""
    return _owned_knowledge_base(db, user_id, KnowledgeBase.name == kb_name)


def resolve_checkpoint_knowledge_base(db, user_id, state):
    """Resume only the original collection, even if its old name has been reused."""
    # Older snapshots can lack a top-level ID. Local evidence may still pin it.
    # Do not use the saved name as a fallback: renames and deletions free names.
    try:
        rows = list((state.get("evidence_ledger") or {}).values())
        rows.extend(state.get("papers") or [])
        ids = [state.get("knowledge_base_id")]
        for row in rows:
            ids.append(row.get("knowledge_base_id"))
            ids.extend(version.get("knowledge_base_id") for version in row.get("document_versions") or [])
        saved_ids = {UUID(str(value)) for value in ids if value is not None}
    except (AttributeError, TypeError, ValueError) as exc:
        raise HTTPException(409, "检查点中的知识库 ID 无效，请新建研究") from exc
    if len(saved_ids) != 1:
        raise HTTPException(409, "无法确认检查点对应的唯一知识库，请新建研究")
    original_id, = saved_ids
    return _owned_knowledge_base(db, user_id, KnowledgeBase.id == original_id)
