"""Handwritten toy inputs only. Export with python audit/replay_example.py NEW_DIRECTORY."""
import json
from pathlib import Path
import sys


def example_files():
    # Each toy paper and each label is invented for checking the arithmetic only.
    initial = {"node": "retrieval", "outcome": "initial"}
    ready = {"node": "analysis", "outcome": "pass"}
    passed = {"node": "review", "outcome": "pass"}
    repair = [initial, ready, {"node": "review", "outcome": "revise"},
              {"node": "revision", "outcome": "updated"}, passed]
    supplement = [initial, {"node": "analysis", "outcome": "retrieve"},
                  {"node": "retrieval", "outcome": "supplement"}, ready, passed]
    cases = [
        {"id": "toy-1", "question": "分别说明甲、乙两份材料的实验条件。",
         "relevant_docs": ["A", "B"], "required_points": ["condition-a", "condition-b"],
         "expected_trace": repair},
        {"id": "toy-2", "question": "丙、丁能否用同一指标比较？说明缺少的资料。",
         "relevant_docs": ["C", "D"], "required_points": ["metric", "missing-data"],
         "expected_trace": supplement},
    ]
    a = {"id": "a", "text": "甲在室内测试。", "human": "supported",
         "judge": "supported", "points": ["condition-a"]}
    c = {"id": "c", "text": "丙报告了平均时延。", "human": "supported",
         "judge": "supported", "points": ["metric"]}
    candidate = [
        {"id": "toy-1", "ranked_docs": ["A", "A", "B"],
         "strategies": {"dense": ["A", "A"], "hybrid": ["A", "A", "B"]},
         "claims": [a, {"id": "b", "text": "乙在室外测试。", "human": "supported",
                        "judge": "uncertain", "points": ["condition-b"]}],
         "trace": repair},
        {"id": "toy-2", "ranked_docs": ["C"], "strategies": {"dense": [], "hybrid": ["C"]},
         "claims": [c, {"id": "d", "text": "丁没有报告时延。", "human": "uncertain",
                        "points": ["missing-data"]}],
         "trace": [initial, ready, passed]},
    ]
    baseline = [
        {"id": "toy-1", "ranked_docs": ["A", "A"],
         "claims": [a, {"id": "b", "text": "乙也在室内测试。", "human": "unsupported",
                        "judge": "supported", "points": ["condition-b"]}],
         "trace": [initial, ready, passed]},
        {"id": "toy-2", "ranked_docs": [], "claims": [], "trace": [initial, ready, passed]},
    ]
    files = {"cases.jsonl": cases, "candidate.jsonl": candidate, "baseline.jsonl": baseline}
    return {name: [json.dumps(row, ensure_ascii=False) + "\n" for row in rows]
            for name, rows in files.items()}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python audit/replay_example.py NEW_DIRECTORY")
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=False)
    for filename, lines in example_files().items():
        (folder / filename).write_text("".join(lines), encoding="utf-8")
