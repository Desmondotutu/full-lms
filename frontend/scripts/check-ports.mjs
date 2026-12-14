/**
 * Fail fast when the E2E ports are already taken.
 *
 * Playwright's webServer waits for its URL until the timeout, then reports a
 * bare "Timed out waiting ..." error. This check names the busy port and the
 * command to stop, so the run says what to do instead of timing out.
 *
 * Run from `npm run test:e2e`, which passes this step. A bare
 * `npx playwright test` skips it.
 */
import net from 'node:net';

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

const busy = [];
for (const { port, stop } of SERVERS) {
  // A dev server may bind IPv4 or IPv6 for "localhost".
  if ((await isBusy(port, '127.0.0.1')) || (await isBusy(port, '::1'))) {
    busy.push(`${port} (${stop})`);
  }
}

if (busy.length === 0) process.exit(0);

console.error('E2E cannot start: port already in use.');
for (const line of busy) console.error(`  ${line}`);
process.exit(1);
