# backend/test_retrieval.py
"""
Manual inspection of what Guide's retriever returns for a query: citations
first, then the chunk text. For scored numbers use `backend/eval_retrieval.py`.
"""
from agents.retrieval import retrieve


def test_query(query: str, n: int = 3):
    result = retrieve(query, k=n)
    print(f"\nQuery: {query}")
    if not result["chunks"]:
        print(f"  (no chunk above threshold — {result['reason']})")
        return
    if result["degraded"]:
        print(f"  DEGRADED: {result['reason']}")
    for source in result["sources"]:
        print(
            f"  [{source['index']}] {source['source']} "
            f"page={source['page']} section={source['section']!r} "
            f"similarity={source['similarity']}"
        )
    for chunk in result["chunks"]:
        print("   - " + chunk["content"][:100].replace("\n", " ") + "...")


if __name__ == "__main__":
    test_query("how do I improve my credit score")
    test_query("government scheme for farmers")
    test_query("how do I repair a motorcycle engine")
