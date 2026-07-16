use rayon::prelude::*;
use serde::Serialize;

#[derive(Debug, Clone)]
pub struct Chunk {
    pub chunk_id: usize,
    pub text: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Finding {
    pub chunk_id: usize,
    pub score: f64,
    pub source: String,
}

pub fn chunk_docs(docs: &[(String, Vec<u8>)], chunk_chars: usize) -> Vec<Chunk> {
    let mut sorted: Vec<&(String, Vec<u8>)> = docs.iter().collect();
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    let mut out = Vec::new();
    let mut cid = 0usize;
    for (_key, body) in sorted {
        let text = String::from_utf8_lossy(body);
        let chars: Vec<char> = text.chars().collect();
        let mut i = 0;
        while i < chars.len() {
            let end = (i + chunk_chars).min(chars.len());
            let piece: String = chars[i..end].iter().collect();
            if !piece.is_empty() {
                out.push(Chunk {
                    chunk_id: cid,
                    text: piece,
                });
                cid += 1;
            }
            i = end;
        }
    }
    out
}

pub fn embed(text: &str, dim: usize) -> Vec<f64> {
    let mut v = vec![0.0f64; dim];
    for b in text.to_lowercase().as_bytes() {
        v[(*b as usize) % dim] += 1.0;
    }
    let norm = v.iter().map(|x| x * x).sum::<f64>().sqrt();
    if norm > 0.0 {
        for x in v.iter_mut() {
            *x /= norm;
        }
    }
    v
}

pub fn cosine(a: &[f64], b: &[f64]) -> f64 {
    a.iter().zip(b.iter()).map(|(x, y)| x * y).sum()
}

pub fn similarity_matrix(vectors: &[Vec<f64>]) -> Vec<Vec<f64>> {
    // Idiomatic Rust concurrency: parallel rows (the priority-D CPU workload).
    vectors
        .par_iter()
        .map(|vi| vectors.iter().map(|vj| cosine(vi, vj)).collect())
        .collect()
}

pub fn rank_findings(
    chunks: &[Chunk],
    vectors: &[Vec<f64>],
    research: &str,
    analysis: &str,
    dim: usize,
    dedup: f64,
    top_k: usize,
) -> Vec<Finding> {
    let rvec = embed(research, dim);
    let avec = embed(analysis, dim);
    let mut scored: Vec<(usize, f64, String, &Vec<f64>)> = chunks
        .iter()
        .zip(vectors.iter())
        .map(|(c, v)| {
            let rs = cosine(v, &rvec);
            let as_ = cosine(v, &avec);
            let source = if rs >= as_ { "research" } else { "analysis" }.to_string();
            (c.chunk_id, rs.max(as_), source, v)
        })
        .collect();
    scored.sort_by(|x, y| y.1.partial_cmp(&x.1).unwrap().then(x.0.cmp(&y.0)));
    let mut kept: Vec<(usize, f64, String, &Vec<f64>)> = Vec::new();
    for (cid, score, source, v) in scored {
        if kept.iter().any(|(_, _, _, kv)| cosine(v, kv) >= dedup) {
            continue;
        }
        kept.push((cid, score, source, v));
        if kept.len() >= top_k {
            break;
        }
    }
    kept.into_iter()
        .map(|(c, s, src, _)| Finding {
            chunk_id: c,
            score: s,
            source: src,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chunk_docs_global_ids_and_sizes() {
        let docs = vec![
            ("doc-001.txt".into(), b"abcdef".to_vec()),
            ("doc-000.txt".into(), b"XYZ".to_vec()),
        ];
        let c = chunk_docs(&docs, 3);
        assert_eq!(
            c.iter().map(|x| x.chunk_id).collect::<Vec<_>>(),
            vec![0, 1, 2]
        );
        assert_eq!(
            c.iter().map(|x| x.text.clone()).collect::<Vec<_>>(),
            vec!["XYZ", "abc", "def"]
        );
    }

    #[test]
    fn embed_l2_normalized_and_deterministic() {
        let v = embed("aaaa", 8);
        // 'a' = 97, 97 % 8 = 1 -> v[1]=4 -> normalized v[1]=1.0, rest 0
        assert!((v[1] - 1.0).abs() < 1e-9);
        assert!((v.iter().map(|x| x * x).sum::<f64>().sqrt() - 1.0).abs() < 1e-9);
        assert_eq!(embed("Hello World", 16), embed("hello world", 16));
    }

    #[test]
    fn cosine_self_is_one() {
        let v = embed("repository analysis", 32);
        assert!((cosine(&v, &v) - 1.0).abs() < 1e-9);
    }

    #[test]
    #[allow(clippy::needless_range_loop)] // indexing is the clearest way to check symmetry
    fn similarity_matrix_diag_and_symmetry() {
        let vecs = vec![embed("alpha", 16), embed("beta", 16), embed("gamma", 16)];
        let m = similarity_matrix(&vecs);
        assert_eq!(m.len(), 3);
        for i in 0..3 {
            assert!((m[i][i] - 1.0).abs() < 1e-9);
        }
        for i in 0..3 {
            for j in 0..3 {
                assert!((m[i][j] - m[j][i]).abs() < 1e-12);
            }
        }
    }

    #[test]
    fn rank_findings_shape_and_determinism() {
        let docs: Vec<(String, Vec<u8>)> = (0..4)
            .map(|i| {
                (
                    format!("doc-{i:03}.txt"),
                    format!("document {i} about agents").into_bytes(),
                )
            })
            .collect();
        let chunks = chunk_docs(&docs, 64);
        let vecs: Vec<Vec<f64>> = chunks.iter().map(|c| embed(&c.text, 16)).collect();
        let a = rank_findings(&chunks, &vecs, "research text", "analysis text", 16, 0.999, 3);
        let b = rank_findings(&chunks, &vecs, "research text", "analysis text", 16, 0.999, 3);
        assert!(a.len() <= 3);
        assert_eq!(
            a.iter().map(|f| f.chunk_id).collect::<Vec<_>>(),
            b.iter().map(|f| f.chunk_id).collect::<Vec<_>>()
        );
        for f in &a {
            assert!(f.source == "research" || f.source == "analysis");
        }
    }
}
