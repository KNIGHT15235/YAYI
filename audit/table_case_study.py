"""Optional, paper-specific reading exercises built from the user's local PDFs.

The schema and target coordinates are curated, NOT inferred by a model. Recheck
every row and offset at build time. Export only the short source excerpts, no
document paths, credentials, page images or whole articles.
"""
import hashlib
import re
import time
from pathlib import Path
from io import BytesIO

from service.bm25_service import BM25Index, HybridConfig
from service.deep_research_v2.citation_repair import prepare_repairs
from service.deep_research_v2.evidence import normalize_paragraph, register_evidence, validate_citations
from service.deep_research_v2.science_roles import evidence_input


STUDIES = [
    dict(key="BIT", sha256="289dcedb0c7edcf100cbb9cba50c202221a2b0a03a60a9f3b804659550c5c119",
         file="BIT_Change_Detection_Transformers.pdf",
         title="Remote Sensing Image Change Detection with Transformers", page=9, table="I",
         query="BIT LEVIR-CD WHU-CD DSIFN-CD F1 IoU OA",
         label="核对方法行", scope="LEVIR-CD 测试集 · 单位为百分比",
         headers=["LEVIR-CD WHU-CD DSIFN-CD", "Pre. / Rec. / F1 / IoU / OA"],
         columns=["Precision", "Recall", "F1", "IoU", "OA"], field_indices=[0, 1, 2, 3, 4],
         row_names=["Base", "BIT"], width=15, target=[1, 2], trap=[0, 2],
         question="BIT 在 LEVIR-CD 上的 F1", unit="%",
         note="基线和 BIT 在同一个表中。数据集和指标都相同，仍要核对方法行。"),
    dict(key="DTCDSCN", sha256="62b955a48c3c119962ffa3d653d388aa23b02f45b49d80ca5ba9a8ed142790a4",
         file="DTCDSCN_Building_Change_Detection.pdf",
         title="Building Change Detection for Remote Sensing Images Using a Dual Task Constrained Deep Siamese Convolutional Network Model",
         page=4, table="I", query="Proposed DTCDSCN WHU Recall Prec F1 Iou",
         label="核对指标列", scope="WHU 建筑物数据集 · 保留原表数值",
         headers=["COMPARISON OF THE MOST RECENT CHANGE DETECTION METHODS", "Method Recall Prec. F1 Iou"],
         columns=["Recall", "Precision", "F1", "IoU"], field_indices=[0, 1, 2, 3],
         row_names=["FC-Siam-diff [12]", "Proposed DTCDSCN"], width=4, target=[1, 2], trap=[1, 1],
         question="DTCDSCN 在 WHU 上的 F1", unit="",
         note="此表先列 Recall，再列 Precision。相邻指标即便来自同一方法，也不能代替 F1。"),
    dict(key="IAug", sha256="cb8bffc657af4b1413f75b77c90593424cff8181db845d0365bd55e9d80bd1d0",
         file="IAug_Building_Change_Detection.pdf",
         title="Adversarial Instance Augmentation for Building Change Detection in Remote Sensing Images",
         page=13, table="II", query="CDNet IAug LEVIR-CD WHU-CD Prec Rec F1",
         label="核对实验条件", scope="WHU-CD 测试集 · 只展示各训练数据比例下的 F1",
         headers=["LEVIR-CD WHU-CD", "5% 20% 100% 5% 20% 100%", "Prec / Rec / F1"],
         columns=["5% 训练数据", "20% 训练数据", "100% 训练数据"], field_indices=[11, 14, 17],
         row_names=["Ours (CDNet)", "Ours (CDNet+IAug)"], width=18, target=[1, 1], trap=[1, 2],
         question="CDNet + IAug 在 WHU-CD 上使用 20% 训练数据时的 F1", unit="",
         note="原表同时列出两个数据集和三种训练数据比例。方法、测试集和指标都相同，训练条件仍可能不同。"),
]


def page_rows(study, text):
    """Fail closed on another edition, a changed row layout, or ambiguous decimals."""
    lines = text.splitlines()
    heading = "TABLE " + study["table"]
    starts = [n for n, line in enumerate(lines) if line.strip() == heading]
    if len(starts) != 1:
        raise ValueError(f"Cannot identify {heading} in {study['file']}")
    body = []
    for line in lines[starts[0] + 1:]:
        if re.fullmatch(r"TABLE [IVX]+", line.strip()):
            break
        body.append(line)
    if not all(h in "\n".join(body) for h in study["headers"]):
        raise ValueError(f"Unexpected table headers in {study['file']}")
    rows = []
    for name in study["row_names"]:
        matched = [s for s in body if re.match(re.escape(name) + r"\s+\d+\.\d+", s)]
        if len(matched) != 1 or text.count(matched[0]) != 1:
            raise ValueError(f"Missing or ambiguous row {name}")
        raw = matched[0].rstrip()
        values = list(re.finditer(r"\d+\.\d+", raw))
        if len(values) != study["width"]:
            raise ValueError(f"Unexpected column count in {name}")
        cells = [{"value": values[i][0], "start": values[i].start(), "end": values[i].end()}
                 for i in study["field_indices"]]
        rows.append({"name": name, "excerpt": raw, "offset": text.index(raw), "cells": cells})
    return rows


def propose_rows(state, rows, problems):
    """Exercise the same candidate retrieval as live Writer, without a model call."""
    if len(problems) != 1:
        raise ValueError("Expected one injected location error")
    materials, [item] = prepare_repairs(state, problems, evidence_input)
    excerpts = {c["quote_id"]: c["quote"] for m in materials for c in m["quote_candidates"]}
    names = {row["excerpt"]: row["name"] for row in rows}
    return {"action": item["action"], "rows": [names[excerpts[c["quote_id"]]] for c in item["candidates"]]}


def build_drills(directory):
    from pypdf import PdfReader

    pages, drills = [], []
    for spec in STUDIES:
        state, pointer_errors = {}, []
        path = Path(directory) / spec["file"]
        contents = path.read_bytes()
        digest = hashlib.sha256(contents).hexdigest()
        if digest != spec["sha256"]:
            raise ValueError(f"PDF edition changed. Recheck headers and coordinates for {path.name}.")
        version = digest[:12]
        reader = PdfReader(BytesIO(contents))
        texts = [p.extract_text() for p in reader.pages]
        for n, text in enumerate(texts, 1):
            pages.append({"id": f"{spec['key']}:{n}", "content": text})
        rows = page_rows(spec, texts[spec["page"] - 1])
        for i, row in enumerate(rows):
            evidence = register_evidence(state, {
                "title": spec["title"], "document_id": spec["key"], "document_version": version,
                "chunk_id": f"{spec['page']}-{i}", "content": row["excerpt"],
                "locator": {"page": spec["page"], "table": spec["table"]},
            }, local=True)
            for j, cell in enumerate(row["cells"]):
                eid = evidence["evidence_id"]
                claim = normalize_paragraph(state, spec["question"], [eid], spec["key"], i * 10 + j, [{
                    "evidence_id": eid, "document_version": version, "quote": cell["value"],
                    "text_span": {"start": cell["start"], "end": cell["end"]}, "locator": evidence["locator"],
                }])
                if [i, j] == spec["trap"]:
                    # Inject a known bad selection, never the correct answer or its coordinates.
                    claim.update(verification_status="insufficient",
                                 claim_text=spec["question"] + " 为 " + cell["value"] + spec["unit"] + "。",
                                 review_details={"location_checks": [{"location_id": "L1", "evidence_id": eid,
                                                                      "relation": "insufficient"}]})
                    pointer_errors.append(claim)
                state["claims"] = [claim]
                if claim["evidence_link_errors"] or validate_citations(state):
                    raise ValueError("A paper exercise contained an invalid evidence location")
        suggestion = propose_rows(state, rows, pointer_errors)
        drills.append({**{k: spec[k] for k in ("key", "file", "title", "table", "page", "scope", "columns",
                  "label", "question", "target", "trap", "unit", "query", "note")}, "version": version, "rows": rows, "suggestion": suggestion})
    index = BM25Index(pages, HybridConfig(), time.monotonic() + 30)
    for drill in drills:
        order = [key for key, _ in index.search(drill["query"], len(pages))]
        chosen = f"{drill['key']}:{drill['page']}"
        drill.update(pages=len(pages), rank=order.index(chosen) + 1 if chosen in order else None)
    return drills
