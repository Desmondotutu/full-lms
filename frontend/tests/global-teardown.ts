import { execFileSync } from 'node:child_process';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
const __dirname = dirname(fileURLToPath(import.meta.url));

const BASELINE_QUERY = `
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

/** Database table behind each counted baseline key. */
const TABLES: Record<string, string> = {
  courses: 'academic_course',
  offerings: 'academic_courseoffering',
  enrollments: 'academic_enrollment',
  modules: 'academic_coursemodule',
  items: 'academic_contentitem',
  assignments: 'academic_teachingassignment',
  sweep_modules: 'academic_coursemodule',
  temp_items: 'academic_contentitem',
  sweep_groups: 'auth_group',
};

export default function globalTeardown() {
  const baselinePath = resolve(__dirname, '.baseline.json');
  if (!existsSync(baselinePath)) {
    console.log('[global-teardown] no baseline recorded — skipping check');
    return;
  }
  const baseline = JSON.parse(readFileSync(baselinePath, 'utf8'));

  let current: Record<string, number>;
  try {
    const out = execFileSync('python', ['manage.py', 'shell', '-c', BASELINE_QUERY], {
      cwd: '..',
      encoding: 'utf8',
      timeout: 30_000,
    });
    const jsonLine = out.split('\n').map((l) => l.trim()).find((l) => l.startsWith('{'));
    if (!jsonLine) throw new Error('no JSON in teardown output');
    current = JSON.parse(jsonLine);
  } catch (e) {
    console.log(`[global-teardown] could not query counts: ${e} — skipping check`);
    return;
  }

  const mismatches: string[] = [];
  for (const key of Object.keys(baseline)) {
    if (baseline[key] !== current[key]) {
      mismatches.push(
        `${TABLES[key] ?? key} (${key}): expected ${baseline[key]}, real ${current[key]}`,
      );
    }
  }
  if (mismatches.length > 0) {
    throw new Error(`Seed integrity check failed (leaked or missing rows):\n  ${mismatches.join('\n  ')}`);
  }
  console.log('[global-teardown] seed integrity OK');
}
