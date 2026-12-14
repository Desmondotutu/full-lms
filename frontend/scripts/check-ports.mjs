/**
 * Fail fast when the E2E ports are already taken.
 *
 * Playwright's webServer waits for its URL until the timeout, then reports a
 * bare "Timed out waiting ..." error. This check names the busy ports and the
 * command to stop, so the run says what to do instead of timing out.
 *
 * Usage: node scripts/check-ports.mjs [port ...]   (default: 3000 8000)
 */
import net from 'node:net';

const DEFAULT_PORTS = [3000, 8000];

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

async function busyPorts(port) {
  // A dev server may bind IPv4 or IPv6 for "localhost".
  return (await isBusy(port, '127.0.0.1')) || (await isBusy(port, '::1'));
}

const ports = process.argv.slice(2).map(Number).filter((n) => Number.isInteger(n) && n > 0);
const check = ports.length > 0 ? ports : DEFAULT_PORTS;

const busy = [];
for (const port of check) {
  if (await busyPorts(port)) busy.push(port);
}

if (busy.length === 0) process.exit(0);

console.error('');
console.error(`E2E cannot start: port ${busy.join(' and ')} already in use.`);
console.error('Stop the dev servers first, then run the E2E suite again:');
if (busy.includes(3000)) console.error('  port 3000  →  stop `npm run dev` in frontend/');
if (busy.includes(8000)) console.error('  port 8000  →  stop `python manage.py runserver`');
console.error('');
process.exit(1);
