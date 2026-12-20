# backend/eval_retrieval.py
"""
Retrieval eval runner — turns "does retrieval feel better?" into numbers.

    python backend/eval_retrieval.py                # score current setup
    python backend/eval_retrieval.py --save --label baseline
    python backend/eval_retrieval.py --save --label bge-small
    python backend/eval_retrieval.py --compare      # last two saved runs

Reads hand-labelled query -> expected keyword cases from
data/eval/retrieval_cases.json and reports:
  hit@1 / hit@3   top-1 / top-3 chunk contains an expected keyword
  MRR             mean reciprocal rank of the first matching chunk
  refusal         out-of-scope questions correctly returned no chunks
  precision       share of returned chunks that contained an expected keyword

The runner uses the same `retrieve()` the live chat uses, so threshold, MMR,
rerank and embedding model all affect the score. Embedding A/B procedure:
  1. run with the current model, `--save --label minilm`
  2. clear the PGVector collection (langchain_pg_embedding /
     langchain_pg_collection) and re-run data/seed/ingest_pdfs.py with
     HF_EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
  3. run again, `--save --label bge-small`, then `--compare`
"""
import argparse
import json
import os
import sys
import time

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(BACKEND_DIR)
sys.path.insert(0, BACKEND_DIR)

CASES_PATH = os.path.join(REPO_DIR, "data", "eval", "retrieval_cases.json")
RESULTS_PATH = os.path.join(REPO_DIR, "data", "eval", "results.jsonl")


def load_cases() -> list[dict]:
    with open(CASES_PATH, encoding="utf-8") as handle:
        return json.load(handle)["cases"]


def _matches(content: str, keywords: list[str]) -> bool:
    lowered = content.lower()
    return any(keyword.lower() in lowered for keyword in keywords)


def evaluate(k: int = 3) -> dict:
    from agents.retrieval import retrieve

    cases = load_cases()
    rows = []

    for case in cases:
        started = time.perf_counter()
        result = retrieve(case["query"], k=k)
        elapsed = time.perf_counter() - started
        chunks = result["chunks"]
        keywords = case.get("expect_keywords") or []

        if case["expect_answer"]:
            rank = None
            for index, chunk in enumerate(chunks, start=1):
                if _matches(chunk["content"], keywords):
                    rank = index
                    break
            rows.append({
                "id": case["id"],
                "kind": "answer",
                "returned": len(chunks),
                "rank": rank,
                "precise": sum(
                    1 for chunk in chunks if _matches(chunk["content"], keywords)
                ),
                "query": case["query"],
                "top": [
                    {"source": c["source"], "page": c["page"], "section": c["section"],
                     "similarity": c["similarity"]}
                    for c in chunks
                ],
                "degraded": result["degraded"],
                "seconds": round(elapsed, 2),
            })
        else:
            rows.append({
                "id": case["id"],
                "kind": "refusal",
                "returned": len(chunks),
                "refused": len(chunks) == 0,
                "query": case["query"],
                "top": [
                    {"source": c["source"], "page": c["page"], "section": c["section"],
                     "similarity": c["similarity"]}
                    for c in chunks
                ],
                "degraded": result["degraded"],
                "seconds": round(elapsed, 2),
            })

    answer_rows = [r for r in rows if r["kind"] == "answer"]
    refusal_rows = [r for r in rows if r["kind"] == "refusal"]

    hit1 = sum(1 for r in answer_rows if r["rank"] == 1) / max(len(answer_rows), 1)
    hit3 = sum(1 for r in answer_rows if r["rank"] and r["rank"] <= k) / max(len(answer_rows), 1)
    mrr = sum(1.0 / r["rank"] for r in answer_rows if r["rank"]) / max(len(answer_rows), 1)
    returned = sum(r["returned"] for r in answer_rows)
    precise = sum(r["precise"] for r in answer_rows)
    refusal = sum(1 for r in refusal_rows if r["refused"]) / max(len(refusal_rows), 1)

    return {
        "cases": len(rows),
        "hit@1": round(hit1, 3),
        "hit@3": round(hit3, 3),
        "mrr": round(mrr, 3),
        "precision": round(precise / returned, 3) if returned else 0.0,
        "refusal": round(refusal, 3),
        "rows": rows,
    }


def print_summary(summary: dict, label: str = "") -> None:
    header = f"Retrieval eval ({label})" if label else "Retrieval eval"
    print(f"\n{header}")
    print(f"  cases: {summary['cases']}   hit@1: {summary['hit@1']:.3f}   "
          f"hit@3: {summary['hit@3']:.3f}   MRR: {summary['mrr']:.3f}   "
          f"precision: {summary['precision']:.3f}   refusal: {summary['refusal']:.3f}")
    for row in summary["rows"]:
        if row["kind"] == "answer":
            mark = "OK " if row["rank"] else "MISS"
            print(f"  [{mark}] #{row['rank'] or '-'} {row['id']}: {row['query'][:52]}")
        else:
            mark = "OK " if row["refused"] else "LEAK"
            print(f"  [{mark}] {row['id']}: {row['query'][:52]} -> {row['returned']} chunk(s)")


def save_result(summary: dict, label: str) -> None:
    from agents.embeddings import active_model

    entry = {
        "label": label or "unlabelled",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "embedding_model": active_model(),
        "hit@1": summary["hit@1"],
        "hit@3": summary["hit@3"],
        "mrr": summary["mrr"],
        "precision": summary["precision"],
        "refusal": summary["refusal"],
    }
    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    with open(RESULTS_PATH, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    print(f"Saved to {os.path.relpath(RESULTS_PATH, REPO_DIR)}")


def compare() -> None:
    if not os.path.exists(RESULTS_PATH):
        print("No saved runs yet — use --save --label <name> first.")
        return
    with open(RESULTS_PATH, encoding="utf-8") as handle:
        entries = [json.loads(line) for line in handle if line.strip()]
    if len(entries) < 2:
        print("Need at least two saved runs to compare.")
        return
    left, right = entries[-2], entries[-1]
    print(f"\n{left['label']} ({left['embedding_model']}) -> "
          f"{right['label']} ({right['embedding_model']})")
    for metric in ("hit@1", "hit@3", "mrr", "precision", "refusal"):
        delta = right[metric] - left[metric]
        print(f"  {metric:10s} {left[metric]:.3f} -> {right[metric]:.3f}  ({delta:+.3f})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--label", default="")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.compare:
        compare()
        return

    summary = evaluate(k=args.k)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print_summary(summary, args.label)
    if args.save:
        save_result(summary, args.label)


if __name__ == "__main__":
    main()
