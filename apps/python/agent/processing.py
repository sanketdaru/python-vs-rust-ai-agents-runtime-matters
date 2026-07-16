"""Pure-Python deterministic pre/post-processing. NO numpy (naive-developer framing).
This module is the behavioral-equivalence anchor — the Rust runtime mirrors it exactly."""
from __future__ import annotations

import math


def chunk_docs(docs, chunk_chars):
    chunks = []
    cid = 0
    for _key, body in sorted(docs, key=lambda kv: kv[0]):
        text = body.decode("utf-8")
        for i in range(0, len(text), chunk_chars):
            piece = text[i:i + chunk_chars]
            if piece:
                chunks.append({"chunk_id": cid, "text": piece})
                cid += 1
    return chunks


def embed(text, dim):
    v = [0.0] * dim
    for b in text.lower().encode("utf-8"):
        v[b % dim] += 1.0
    norm = math.sqrt(sum(x * x for x in v))
    if norm > 0.0:
        v = [x / norm for x in v]
    return v


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def similarity_matrix(vectors):
    """Full NxN cosine matrix — the scalable CPU workload (single-threaded, no numpy)."""
    n = len(vectors)
    m = [[0.0] * n for _ in range(n)]
    for i in range(n):
        vi = vectors[i]
        for j in range(n):
            m[i][j] = cosine(vi, vectors[j])
    return m


def rank_findings(chunks, vectors, research_summary, analysis_summary,
                  dim, dedup_similarity, top_k):
    rvec = embed(research_summary, dim)
    avec = embed(analysis_summary, dim)
    scored = []
    for chunk, vec in zip(chunks, vectors):
        rs = cosine(vec, rvec)
        as_ = cosine(vec, avec)
        source = "research" if rs >= as_ else "analysis"
        scored.append((chunk["chunk_id"], max(rs, as_), source, vec))
    scored.sort(key=lambda t: (-t[1], t[0]))
    kept = []
    for cid, score, source, vec in scored:
        if any(cosine(vec, kv) >= dedup_similarity for _, _, _, kv in kept):
            continue
        kept.append((cid, score, source, vec))
        if len(kept) >= top_k:
            break
    return [{"chunk_id": c, "score": s, "source": src} for c, s, src, _ in kept]
