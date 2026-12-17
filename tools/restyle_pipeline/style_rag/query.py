#!/usr/bin/env python3
"""Query the offline fiction/ BM25+TF-IDF hybrid style RAG index."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

STYLE_RAG_DIR = Path(__file__).resolve().parent
if str(STYLE_RAG_DIR) not in sys.path:
    sys.path.insert(0, str(STYLE_RAG_DIR))

from build_index import DEFAULT_INDEX_DIR, SCENE_RULES, tokenize_zh  # noqa: E402


class StyleRagSearcher:
    """Pure-Python BM25 + TF-IDF cosine hybrid retriever with scene tag filtering."""

    def __init__(self, index_dir: Path = DEFAULT_INDEX_DIR) -> None:
        chunks_path = index_dir / "chunks.jsonl"
        idx_path = index_dir / "bm25_tfidf_index.json.gz"
        if not chunks_path.is_file() or not idx_path.is_file():
            raise SystemExit(f"Index not found in {index_dir}. Run build_index.py first.")

        self.chunks: list[dict[str, Any]] = [
            json.loads(line)
            for line in chunks_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        with gzip.open(idx_path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        self.n_docs: int = data["n_docs"]
        self.avgdl: float = data["avgdl"]
        self.doc_lens: list[int] = data["doc_lens"]
        self.doc_norms: list[float] = data["doc_norms"]
        self.df: dict[str, int] = data["df"]
        self.idf: dict[str, float] = data["idf"]
        self.postings: dict[str, list[list[int]]] = data["postings"]

    def search(
        self,
        query: str,
        tag: str | None = None,
        top_k: int = 3,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> list[dict[str, Any]]:
        q_toks = tokenize_zh(query)
        if not q_toks:
            return []
        q_tf = Counter(q_toks)

        bm25_scores: dict[int, float] = defaultdict(float)
        tfidf_dots: dict[int, float] = defaultdict(float)
        q_norm_sq = 0.0

        for term, qf in q_tf.items():
            if term not in self.postings:
                continue
            df_val = self.df[term]
            bm25_idf = math.log((self.n_docs - df_val + 0.5) / (df_val + 0.5) + 1.0)
            tfidf_idf = self.idf[term]
            qw = (1.0 + math.log(qf)) * tfidf_idf
            q_norm_sq += qw * qw

            for doc_id, tf_val in self.postings[term]:
                dl = self.doc_lens[doc_id]
                denom = tf_val + k1 * (1.0 - b + b * dl / max(1.0, self.avgdl))
                bm25_scores[doc_id] += bm25_idf * (tf_val * (k1 + 1.0)) / denom
                dw = (1.0 + math.log(tf_val)) * tfidf_idf
                tfidf_dots[doc_id] += qw * dw

        if not bm25_scores:
            return []

        q_norm = math.sqrt(q_norm_sq) if q_norm_sq > 0 else 1.0
        max_bm25 = max(bm25_scores.values()) or 1.0

        scored: list[tuple[float, int]] = []
        for doc_id, b_score in bm25_scores.items():
            ch = self.chunks[doc_id]
            if tag and tag not in ch["tags"]:
                continue
            cos_sim = tfidf_dots[doc_id] / (q_norm * self.doc_norms[doc_id])
            hybrid = 0.65 * (b_score / max_bm25) + 0.35 * cos_sim
            scored.append((hybrid, doc_id))

        scored.sort(key=lambda x: -x[0])
        results: list[dict[str, Any]] = []
        for score, doc_id in scored[:top_k]:
            ch = self.chunks[doc_id]
            results.append({
                "score": round(score, 4),
                "id": ch["id"],
                "source": ch["source"],
                "char_len": ch["char_len"],
                "tags": ch["tags"],
                "text": ch["text"],
            })
        return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Query offline fiction/ style RAG index")
    parser.add_argument("--query", required=True, help="Query text")
    parser.add_argument("--tag", choices=sorted(SCENE_RULES), default=None, help="Filter by scene tag")
    parser.add_argument("--top-k", type=int, default=3, help="Number of results to return")
    parser.add_argument("--index-dir", type=Path, default=DEFAULT_INDEX_DIR, help="Index directory")
    args = parser.parse_args()

    searcher = StyleRagSearcher(args.index_dir)
    hits = searcher.search(args.query, tag=args.tag, top_k=args.top_k)
    print(json.dumps(hits, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
