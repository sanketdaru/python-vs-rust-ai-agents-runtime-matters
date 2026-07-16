import http from 'k6/http';
import { check } from 'k6';

const TARGET = __ENV.TARGET_URL;            // e.g. http://python-agent:8001/invoke
const RATE = parseInt(__ENV.RATE || '20');  // requests/sec

export const options = {
  scenarios: {
    latency: {
      executor: 'constant-arrival-rate',
      rate: RATE, timeUnit: '1s', duration: __ENV.DURATION || '30s',
      // maxVUs must exceed rate * iteration_seconds or the open model can't sustain the offered
      // rate (dropped iterations) and "achieved rps" decouples from offered — a load-generator
      // artifact, not the agent's ceiling. Sized for the sweep's top rate; override via env.
      preAllocatedVUs: parseInt(__ENV.PREALLOC_VUS || '200'),
      maxVUs: parseInt(__ENV.MAX_VUS || '2000'),
    },
  },
  thresholds: { http_req_duration: ['p(95)<5000'] },
};

export default function () {
  const res = http.post(TARGET, JSON.stringify({ query: 'what is this repo about?' }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '60s' });
  check(res, { 'status 200': (r) => r.status === 200 });
}
