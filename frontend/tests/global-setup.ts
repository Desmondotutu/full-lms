/**
 * Dev-only Playwright setup: drop the DRF throttle counters before a run.
 *
 * The stack allows 60 anonymous requests per hour per IP. Browsers share that
 * bucket, so a few page loads can lock the login endpoint for the rest of the
 * hour and the run fails before it checks anything. This deletes only the
 * `throttle_*` keys (never a full cache flush) and is best-effort: if the
 * backend is not reachable the run continues as before.
 */
import { execFileSync } from 'node:child_process';

const CLEAR = `
import os, redis
r = redis.Redis.from_url(os.getenv('REDIS_URL', 'redis://127.0.0.1:6379/1'))
keys = list(r.scan_iter('*throttle*'))
if keys:
    r.delete(*keys)
print(f'cleared {len(keys)} throttle keys')
`;

export default function globalSetup() {
  try {
    const out = execFileSync('python', ['manage.py', 'shell', '-c', CLEAR], {
      cwd: '..',
      encoding: 'utf8',
      timeout: 30_000,
    });
    const line = out.split('\n').find((l) => l.includes('throttle keys'));
    if (line) console.log(`[global-setup] ${line.trim()}`);
  } catch {
    console.log('[global-setup] could not clear throttle keys — continuing');
  }
}
