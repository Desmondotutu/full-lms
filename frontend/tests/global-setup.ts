/**
 * Dev-only Playwright setup: drop the DRF throttle counters before a run and
 * record baseline row counts so teardown can detect leaked data.
 */
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
const __dirname = dirname(fileURLToPath(import.meta.url));

const CLEAR = `
import os, redis
r = redis.Redis.from_url(os.getenv('REDIS_URL', 'redis://127.0.0.1:6379/1'))
keys = list(r.scan_iter('*throttle*'))
if keys:
    r.delete(*keys)
print(f'cleared {len(keys)} throttle keys')
`;

const BASELINE = `
import json
from academic.models import Course, CourseOffering, Enrollment, CourseModule, ContentItem
from academic.models.teaching import TeachingAssignment
from django.contrib.auth.models import Group
print(json.dumps({
  'courses': Course.objects.count(),
  'offerings': CourseOffering.objects.count(),
  'enrollments': Enrollment.objects.count(),
  'modules': CourseModule.objects.count(),
  'items': ContentItem.objects.count(),
  'assignments': TeachingAssignment.objects.count(),
  'sweep_modules': CourseModule.objects.filter(title__startswith='Sweep Temp').count(),
  'temp_items': ContentItem.objects.filter(title__startswith='Temp confirm-delete item').count(),
  'sweep_groups': Group.objects.filter(name='Sweep Temp Group').count(),
}))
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

  try {
    const out = execFileSync('python', ['manage.py', 'shell', '-c', BASELINE], {
      cwd: '..',
      encoding: 'utf8',
      timeout: 30_000,
    });
    const jsonLine = out.split('\n').map((l) => l.trim()).find((l) => l.startsWith('{'));
    if (jsonLine) {
      writeFileSync(resolve(__dirname, '.baseline.json'), jsonLine + '\n', 'utf8');
      console.log(`[global-setup] baseline recorded: ${jsonLine}`);
    }
  } catch (e) {
    console.log('[global-setup] could not record baseline — continuing');
  }
}
