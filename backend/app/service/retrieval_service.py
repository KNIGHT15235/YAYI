
"""
知识库检索服务 - 基于 Milvus

功能：
1. retrieve_content - 从指定集合检索内容
2. retrieve_from_knowledge_base - 从知识库检索内容
"""

from typing import List, Dict, Any, Optional
import logging
import math
from contextlib import nullcontext
from service.milvus_service import get_milvus_service
from service.embedding_service import generate_embedding, rerank_similarity
from service.bm25_service import HybridConfig, reciprocal_rank_fusion

logger = logging.getLogger(__name__)


def search_chunks(collection_name, question, top_k=10, kb_id=None, rerank=True):
    """Independent dense + BM25 recall, RRF fusion, then the existing reranker."""
    top_k = max(1, min(int(top_k), 50))
    config = HybridConfig.from_env()
    vectors = generate_embedding([question])
    if not vectors or not vectors[0] or len(vectors[0]) != 1024:
        raise ValueError("查询向量生成失败")
    service = get_milvus_service()
    candidate_k = max(top_k, config.candidates) if config.enabled else top_k
    dense = service.search(collection_name, vectors[0], top_k=candidate_k, kb_id=kb_id)
    chunks = dense
    warnings = []
    method = "vector"
    if config.enabled:
        try:
            lexical = service.search_keyword(collection_name, question, top_k=candidate_k,
                                             kb_id=kb_id, config=config)
            chunks = reciprocal_rank_fusion(dense, lexical, config.rrf_k)
            method = "hybrid"
        except Exception as exc:
            logger.warning("BM25 unavailable (%s); using vector recall", type(exc).__name__)
            warnings.append("关键词检索暂不可用，已降级为向量检索")
            # Match the previous vector-only candidate and rerank budget on failure.
            chunks = dense[:top_k]
    if method == "hybrid":
        chunks = chunks[:max(top_k, config.rerank_candidates)]
    result = {"results": chunks[:top_k], "reranked": False, "warning": "；".join(warnings) or None,
              "retrieval_method": method}
    if not rerank or not chunks:
        return result
    try:
        scores, _ = rerank_similarity(question, [row.get("content", "") for row in chunks])
        if len(scores) != len(chunks) or not all(math.isfinite(float(score)) for score in scores):
            raise ValueError("重排分数缺失")
        result["results"] = sorted(
            [{**row, "rerank_score": float(score)} for row, score in zip(chunks, scores)],
            key=lambda row: row["rerank_score"], reverse=True)[:top_k]
        result["reranked"] = True
    except Exception as exc:
        logger.warning("Rerank unavailable (%s); preserving %s results", type(exc).__name__, method)
        warnings.append("重排服务暂不可用，已按混合召回排序返回结果" if method == "hybrid"
                        else "重排服务暂不可用，已按向量相似度返回结果")
        result["warning"] = "；".join(warnings)
    return result


def retrieve_content(
    indexNames: str,
    question: str,
    top_k: int = 10,
    kb_id: Optional[str] = None,
    *, knowledge_base_id=None, hydrate=False, db=None, diagnostics=None,
) -> List[Dict[str, Any]]:
    """
    检索相关内容

    Args:
        indexNames: 集合名称（知识库索引）
        question: 查询问题
        top_k: 返回结果数量
        kb_id: 知识库ID（可选过滤）

    Returns:
        检索结果列表
    """
    try:
        search = search_chunks(indexNames, question, top_k, kb_id)
        if diagnostics is not None:
            diagnostics.update({k: search.get(k) for k in ("retrieval_method", "reranked", "warning")})
        results = search["results"]
        from core.database import SessionLocal
        from service.document_assets import enrich_chunks
        with (nullcontext(db) if db is not None else SessionLocal()) as session:
            results = enrich_chunks(session, indexNames, results, knowledge_base_id,
                                    hydrate=hydrate, query=question)
        if knowledge_base_id is not None:
            # Orphan / legacy vectors do not prove a document-version binding.
            # They must be reingested before participating in precise research.
            results = [row for row in results if row.get("knowledge_base_id") == str(knowledge_base_id)]

        # 3. 格式化结果
        extracted_data = []
        for i, result in enumerate(results, start=1):
            message = {
                "id": i,
                "document_id": result.get("document_id", result.get("doc_id", "N/A")),
                "knowledge_base_id": result.get("knowledge_base_id"),
                "document_name": result.get("filename", "N/A"),
                "content_with_weight": result.get("content", ""),
                "score": result.get("score", 0),
                "rerank_score": result.get("rerank_score"),
                "chunk_id": result.get("id"),
                "chunk_index": result.get("chunk_index"),
                "document_version": result.get("document_version"),
                "locators": result.get("locators", []),
                "assets": result.get("assets", []),
                "asset_ids": result.get("asset_ids", []),
                "asset_hydration": result.get("asset_hydration", {}),
                "text_start": result.get("text_start"), "text_end": result.get("text_end"),
                "evidence_id": result.get("evidence_id"),
                "content_hash": result.get("content_hash"),
                "download_url": result.get("download_url"),
            }
            extracted_data.append(message)

        return extracted_data

    except Exception as e:
        if knowledge_base_id is not None:
            raise
        print(f"检索错误: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


def retrieve_from_knowledge_base(
    kb_name: str,
    question: str,
    top_k: int = 10,
    *, user_id=None, knowledge_base_id=None, diagnostics=None,
) -> List[Dict[str, Any]]:
    """
    从知识库检索内容

    Args:
        kb_name: 知识库名称
        question: 查询问题
        top_k: 返回结果数量

    Returns:
        检索结果列表
    """
    if user_id is not None:
        from core.database import SessionLocal
        from service.knowledge_access import resolve_owned_knowledge_base, collection_for_name
        with SessionLocal() as db:
            kb = resolve_owned_knowledge_base(db, user_id, kb_name)
            if knowledge_base_id is not None and str(kb.id) != str(knowledge_base_id):
                raise ValueError("知识库身份与已授权研究范围不一致")
            return retrieve_content(collection_for_name(kb.name), question, top_k,
                                    knowledge_base_id=kb.id, hydrate=True, db=db, diagnostics=diagnostics)
    if knowledge_base_id is not None:
        raise ValueError("读取结构化文献资产需要真实用户身份")
    # Legacy internal callers retain text retrieval; no full asset hydration.
    collection_name = f"kb_{kb_name}".lower().replace(" ", "_")
    return retrieve_content(collection_name, question, top_k)
