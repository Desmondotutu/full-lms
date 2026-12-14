/**
 * Fail fast when the E2E ports are already taken.
 *
 * Playwright's webServer waits for its URL until the timeout, then reports a
 * bare "Timed out waiting ..." error. This check names the busy port, the
 * process that holds it and the command to stop, so the run says what to do
 * instead of timing out. A stale `vite preview` or `uvicorn` from a killed run
 * is the usual cause; the PID is there to kill it.
 *
 * Run from `npm run test:e2e`, which passes this step. A bare
 * `npx playwright test` skips it.
 */
import net from 'node:net';
import { execFileSync } from 'node:child_process';

const SERVERS = [
  { port: 3000, stop: 'stop `npm run dev` in frontend/' },
  { port: 8000, stop: 'stop `python manage.py runserver`' },
];

/** True when something accepts a TCP connection on this port. */
function isBusy(port, host) {
  return new Promise((resolve) => {
    const socket = net.connect({ port, host });
    const done = (busy) => {
      socket.destroy();
      resolve(busy);
    };
    socket.setTimeout(500);
    socket.once('connect', () => done(true));
    socket.once('timeout', () => done(false));
    socket.once('error', (err) => done(err.code !== 'ECONNREFUSED'));
  });
}

/** Best effort: "name (PID 1234)" for the process listening on the port, or "". */
function owner(port) {
  try {
    if (process.platform === 'win32') {
      const netstat = execFileSync('netstat', ['-ano'], { encoding: 'utf8' });
      const line = netstat
        .split('\n')
        .find((l) => l.includes(`:${port} `) && /\sLISTENING\s/i.test(l));
      const pid = line?.trim().split(/\s+/).pop();
      if (!pid || pid === '0') return '';
      const csv = execFileSync('tasklist', ['/FI', `PID eq ${pid}`, '/FO', 'CSV', '/NH'], {
        encoding: 'utf8',
      });
      const name = csv.split(',')[0].replace(/"/g, '').trim();
      return name ? `${name} (PID ${pid})` : '';
    }
    const pid = execFileSync('lsof', ['-nP', `-iTCP:${port}`, '-sTCP:LISTEN', '-t'], {
      encoding: 'utf8',
    })
      .trim()
      .split('\n')[0];
    if (!pid) return '';
    const name = execFileSync('ps', ['-p', pid, '-o', 'comm='], { encoding: 'utf8' }).trim();
    return name ? `${name} (PID ${pid})` : '';
  } catch {
    return '';
  }
}

const busy = [];
for (const { port, stop } of SERVERS) {
  // A dev server may bind IPv4 or IPv6 for "localhost".
  if ((await isBusy(port, '127.0.0.1')) || (await isBusy(port, '::1'))) {
    const who = owner(port);
    busy.push(`${port}${who ? ` by ${who}` : ''} — ${stop}`);
  }
}

if (busy.length === 0) process.exit(0);

console.error('E2E cannot start: port already in use.');
for (const line of busy) console.error(`  ${line}`);
process.exit(1);
