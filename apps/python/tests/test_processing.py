import math

from agent.processing import chunk_docs, embed, cosine, rank_findings


def test_chunk_docs_global_ids_and_sizes():
    docs = [("doc-001.txt", b"abcdef"), ("doc-000.txt", b"XYZ")]
    chunks = chunk_docs(docs, chunk_chars=3)
    # sorted by key: doc-000 ("XYZ") -> chunk 0; doc-001 ("abcdef") -> chunks 1,2
    assert [c["chunk_id"] for c in chunks] == [0, 1, 2]
    assert [c["text"] for c in chunks] == ["XYZ", "abc", "def"]


def test_embed_is_l2_normalized():
    v = embed("aaaa", dim=8)
    assert abs(math.sqrt(sum(x * x for x in v)) - 1.0) < 1e-9
    assert len(v) == 8


def test_embed_deterministic():
    assert embed("Hello World", 16) == embed("hello world", 16)  # normalize lowercases


def test_cosine_identical_is_one():
    v = embed("repository analysis", 32)
    assert abs(cosine(v, v) - 1.0) < 1e-9


def test_similarity_matrix_diag_and_symmetry():
    from agent.processing import similarity_matrix
    vecs = [embed("alpha", 16), embed("beta", 16), embed("gamma", 16)]
    m = similarity_matrix(vecs)
    assert len(m) == 3 and len(m[0]) == 3
    for i in range(3):
        assert abs(m[i][i] - 1.0) < 1e-9          # diagonal = self-similarity
    for i in range(3):
        for j in range(3):
            assert abs(m[i][j] - m[j][i]) < 1e-12  # symmetric


def test_rank_findings_shape_and_determinism():
    docs = [(f"doc-{i:03d}.txt", f"document {i} about agents".encode()) for i in range(4)]
    chunks = chunk_docs(docs, chunk_chars=64)
    vecs = [embed(c["text"], 16) for c in chunks]
    out = rank_findings(chunks, vecs, "research text", "analysis text",
                        dim=16, dedup_similarity=0.999, top_k=3)
    assert len(out) <= 3
    for f in out:
        assert set(f) == {"chunk_id", "score", "source"}
        assert f["source"] in ("research", "analysis")
    # deterministic: same inputs -> same output
    out2 = rank_findings(chunks, vecs, "research text", "analysis text",
                         dim=16, dedup_similarity=0.999, top_k=3)
    assert out == out2
