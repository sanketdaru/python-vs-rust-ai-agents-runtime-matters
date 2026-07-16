use metrics_exporter_prometheus::{PrometheusBuilder, PrometheusHandle};
use metrics_process::Collector;

pub fn init() -> PrometheusHandle {
    PrometheusBuilder::new()
        .set_buckets(&[
            // top buckets extend past 10s so saturated step latencies still land in a finite bucket
            // (else histogram_quantile over an all-+Inf population returns NaN).
            0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0,
        ])
        .expect("buckets")
        .install_recorder()
        .expect("install prometheus recorder")
}

/// Self-reported process metrics from /proc/self (process_cpu_seconds_total,
/// process_resident_memory_bytes, ...) — the fair, cgroup-independent CPU/RSS source. The recorder
/// must already be installed. Call `collect()` on the returned collector before each /metrics render.
pub fn process_collector() -> Collector {
    let c = Collector::default();
    c.describe();
    c
}

pub fn record_step(step: &'static str, secs: f64) {
    metrics::histogram!("agent_step_seconds", "step" => step).record(secs);
}
pub fn inc_request() {
    metrics::counter!("agent_requests_total").increment(1);
}
pub fn inc_llm(step: &'static str) {
    metrics::counter!("agent_llm_calls_total", "step" => step).increment(1);
}
pub fn inc_tool() {
    metrics::counter!("agent_tool_calls_total").increment(1);
}
pub fn inflight(delta: f64) {
    metrics::gauge!("agent_inflight").increment(delta);
}
