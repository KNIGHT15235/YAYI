"""Rebuild the standalone HTML from synthetic graph runs and the shared React view."""
import argparse
import asyncio
import json
import logging
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


async def record():
    # Import inside the event loop so the Windows loopback socket pair exists.
    # The same guard used by the test suite disables dotenv and external sockets.
    import run_offline_regressions  # noqa: F401
    logging.disable(logging.WARNING)
    from interview_scenario import replay
    results = []
    for case in ("repaired", "gap", "unavailable"):
        data = await replay(case)
        print(case, data["outcome"], data["stop_reason"], data["reviews"])
        # A timestamp for locally generated fixtures conveys no evidence. Keep
        # the portable HTML reproducible when the code and source files match.
        for row in [*data["papers"], *data["evidence_ledger"].values()]:
            row.pop("retrieved_at", None)
        results.append(data)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "frontend" / "dist-demo" / "雅意科研工作台.html")
    parser.add_argument("--papers", type=Path, help="Optional directory with the three named remote-sensing PDFs")
    parser.add_argument("--check", action="store_true", help="Run the scenarios without building HTML")
    args = parser.parse_args()
    data = asyncio.run(record())
    expected = ["quality_passed", "review_budget_exhausted", "review_unavailable"]
    progress = [[review["supported"] for review in row["reviews"]] for row in data]
    if ([row["stop_reason"] for row in data] != expected or progress != [[4, 6], [4, 6], [0, 0]]
            or not data[1]["research_brief"]["gaps"] or data[2]["claim_verification"]["checked"]
            or [e["change"] for e in data[0]["research_brief"]["revisions"]] != ["citation", "text"]):
        raise RuntimeError("Unexpected research outcome, refusing to publish an invalid replay.")
    exercises = []
    if args.papers:
        from table_case_study import build_drills
        exercises = build_drills(args.papers)
        for study in exercises:
            row, col = study["target"]
            cell = study["rows"][row]["cells"][col]
            print(study["key"], "p.", study["page"], "table", study["table"], "target", cell["value"],
                  "page rank", study["rank"], "of", study["pages"], "candidates", study["suggestion"]["rows"])
    if args.check:
        return
    with tempfile.TemporaryDirectory(prefix="yayi-replay-") as temporary:
        snapshot = Path(temporary) / "replays.json"
        snapshot.write_text(json.dumps({"records": data, "exercises": exercises}, ensure_ascii=False), encoding="utf-8")
        subprocess.run(["node", "scripts/build-demo.mjs", str(snapshot), str(args.out.resolve())],
                       cwd=ROOT / "frontend", check=True)


if __name__ == "__main__":
    main()
