import http from 'k6/http';
import { check } from 'k6';

const TARGET = __ENV.TARGET_URL;

export const options = {
  scenarios: {
    throughput: {
      executor: 'ramping-arrival-rate',
      startRate: 5, timeUnit: '1s',
      // maxVUs sized above peak_rate * iteration_seconds so the ramp isn't VU-starved (dropped
      // iterations would understate achieved throughput). Override via env.
      preAllocatedVUs: parseInt(__ENV.PREALLOC_VUS || '200'),
      maxVUs: parseInt(__ENV.MAX_VUS || '2000'),
      stages: [
        { target: 20, duration: '15s' },
        { target: 50, duration: '15s' },
        { target: 100, duration: '15s' },
        { target: 200, duration: '15s' },
      ],
    },
  },
};

export default function () {
  const res = http.post(TARGET, JSON.stringify({ query: 'what is this repo about?' }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '60s' });
  check(res, { 'status 200': (r) => r.status === 200 });
}
