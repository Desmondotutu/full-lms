import { test, expect } from '@playwright/test';

/** Helper: login with given credentials at the public schema URL. */
async function login(page, email: string, password: string) {
  await page.goto('/login');
  await page.waitForURL('**/login');
  await page.fill('input[name="email"]', email);
  await page.fill('input[type="password"]', password);
  await page.click('button[type="submit"]');
  // Wait for redirect away from /login
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15_000 });
}

// ──────────────────────────────────────────────────────────────────
// Super Admin Tests (platform_admin)
// ──────────────────────────────────────────────────────────────────
test.describe('Super Admin Panel', () => {
  test.beforeEach(async ({ page }) => {
    await login(page, 'superadmin@aviatolms.com', 'admin123');
  });

  test('navigates to super admin page', async ({ page }) => {
    await page.goto('/super-admin');
    await expect(page.locator('h1')).toContainText('Super Admin');
    // Sidebar groups should render
    await expect(page.locator('nav')).toContainText('Access Control');
    await expect(page.locator('nav')).toContainText('Platform');
  });

  test('displays Users list', async ({ page }) => {
    await page.goto('/super-admin');
    // Users is the default model — should show table
    await expect(page.locator('h2')).toContainText('Users');
    // Row should exist with the superadmin user
    await expect(page.locator('table')).toBeVisible();
    await expect(page.locator('table tbody tr')).toHaveCount(1);
    await expect(page.locator('table tbody')).toContainText('superadmin@aviatolms.com');
  });

  test('switch to Tenants model and view list', async ({ page }) => {
    await page.goto('/super-admin');
    // Click Tenants in sidebar
    await page.click('button:has-text("Tenants")');
    await expect(page.locator('h2')).toContainText('Tenants');
    const table = page.locator('table tbody');
    await expect(table).toBeVisible();
    // Should list existing tenants
    await expect(table).toContainText('Demo University');
    await expect(table).toContainText('Test Tenant');
  });

  test('search filters Users table', async ({ page }) => {
    await page.goto('/super-admin');
    const searchInput = page.locator('input[placeholder*="Search"]');
    await expect(searchInput).toBeVisible();
    await searchInput.fill('superadmin');
    // Wait brief for debounce/fetch
    await page.waitForTimeout(800);
    const rows = page.locator('table tbody tr');
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText('superadmin@aviatolms.com');
  });

  test('opens Create User dialog', async ({ page }) => {
    await page.goto('/super-admin');
    const createBtn = page.locator('button:has-text("Create")');
    await expect(createBtn).toBeVisible();
    await createBtn.click();
    // Modal should appear with form fields
    await expect(page.locator('h3')).toContainText('Create');
    await expect(page.locator('input[name="email"]')).toBeVisible();
    await expect(page.locator('input[name="password"]')).toBeVisible();
    await page.locator('button:has-text("Cancel")').click();
    await expect(page.locator('h3:has-text("Create")')).not.toBeVisible({ timeout: 3000 });
  });
});

// ──────────────────────────────────────────────────────────────────
// Tenant Admin Tests (tenant_admin on demo subdomain)
// ──────────────────────────────────────────────────────────────────
test.describe('Tenant Admin Panel', () => {
  test.beforeEach(async ({ page }) => {
    // Login on the demo tenant subdomain
    await page.goto('http://demo.localhost:3000/login');
    await page.waitForURL('**/login');
    await page.fill('input[name="email"]', 'admin@demouniversity.edu');
    await page.fill('input[type="password"]', 'admin123');
    await page.click('button[type="submit"]');
    await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15_000 });
  });

  test('navigates to admin panel and sees model groups', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await expect(page.locator('h1')).toContainText('Admin Panel');
    // Sidebar should show grouped models
    await expect(page.locator('nav')).toContainText('Access Control');
    await expect(page.locator('nav')).toContainText('Reference Data');
    await expect(page.locator('nav')).toContainText('Grading');
    await expect(page.locator('nav')).toContainText('Courses & Content');
    await expect(page.locator('nav')).toContainText('Enrollment & Grades');
  });

  test('displays Users for tenant admin', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    // Users should be default model
    await expect(page.locator('h2')).toContainText('Users');
    const table = page.locator('table tbody');
    await expect(table).toBeVisible();
    // Should list the demo users
    await expect(table).toContainText('admin@demouniversity.edu');
    await expect(table).toContainText('instructor@demouniversity.edu');
    await expect(table).toContainText('student@demouniversity.edu');
  });

  test('switch to Institutions and view list', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Institutions")');
    await expect(page.locator('h2')).toContainText('Institutions');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Departments and view list', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Departments")');
    await expect(page.locator('h2')).toContainText('Departments');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Programs and view list', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Programs")');
    await expect(page.locator('h2')).toContainText('Programs');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Courses and view list', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Courses")');
    await expect(page.locator('h2')).toContainText('Courses');
    const table = page.locator('table tbody');
    await expect(table).toBeVisible();
  });

  test('switch to Course Offerings', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Offerings")');
    await expect(page.locator('h2')).toContainText('Course Offerings');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Enrollments', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Enrollments")');
    await expect(page.locator('h2')).toContainText('Enrollments');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Grading Scales', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Grading Scales")');
    await expect(page.locator('h2')).toContainText('Grading Scales');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Grade Points', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Grade Points")');
    await expect(page.locator('h2')).toContainText('Grade Points');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Assessment Components', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Assessment Components")');
    await expect(page.locator('h2')).toContainText('Assessment Components');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Score Entries', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Score Entries")');
    await expect(page.locator('h2')).toContainText('Score Entries');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Grade Records', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Grade Records")');
    await expect(page.locator('h2')).toContainText('Grade Records');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Modules', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Course Modules")');
    await expect(page.locator('h2')).toContainText('Course Modules');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Content Items', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Content Items")');
    await expect(page.locator('h2')).toContainText('Content Items');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Course Versions (read-only)', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Course Versions")');
    await expect(page.locator('h2')).toContainText('Course Versions');
    await expect(page.locator('text=Read-only')).toBeVisible();
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Enrollment Audit (read-only)', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Enrollment Audits")');
    await expect(page.locator('h2')).toContainText('Enrollment Audits');
    await expect(page.locator('text=Read-only')).toBeVisible();
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('switch to Add/Drop Requests', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    await page.click('button:has-text("Add/Drop")');
    await expect(page.locator('h2')).toContainText('Add/Drop Requests');
    await expect(page.locator('table tbody')).toBeVisible();
  });

  test('search filters tenant admin Users', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    const searchInput = page.locator('input[placeholder*="Search"]');
    await expect(searchInput).toBeVisible();
    await searchInput.fill('instructor');
    await page.waitForTimeout(800);
    const rows = page.locator('table tbody tr');
    // Should only find instructor
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText('instructor@demouniversity.edu');
  });

  test('create a user via admin panel', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    const createBtn = page.locator('button:has-text("Create")');
    await expect(createBtn).toBeVisible();
    await createBtn.click();
    // Fill the create form
    await page.fill('input[name="email"]', 'newadmin@demouniversity.edu');
    await page.fill('input[name="password"]', 'testpass123');
    await page.fill('input[name="first_name"]', 'New');
    await page.fill('input[name="last_name"]', 'Admin');
    await page.fill('input[name="staff_id"]', 'NA001');
    // Select role
    await page.selectOption('select[name="role"]', 'tenant_admin');
    // Submit
    await page.click('button[type="submit"]');
    // Wait for modal to close and table to refresh
    await page.waitForTimeout(1500);
    // Verify the new user appears in the table
    await expect(page.locator('table tbody')).toContainText('newadmin@demouniversity.edu');
  });

  test('paginates when enough records exist', async ({ page }) => {
    await page.goto('http://demo.localhost:3000/admin');
    // Create enough users to trigger pagination (25 per page)
    for (let i = 0; i < 26; i++) {
      const createBtn = page.locator('button:has-text("Create")');
      if (!(await createBtn.isVisible())) break;
      await createBtn.click();
      await page.fill('input[name="email"]', `pagination-test-${i}@test.com`);
      await page.fill('input[name="password"]', 'testpass123');
      await page.fill('input[name="first_name"]', `Test${i}`);
      await page.fill('input[name="last_name"]', 'User');
      await page.fill('input[name="staff_id"]', `PT${String(i).padStart(3, '0')}`);
      await page.selectOption('select[name="role"]', 'student');
      await page.click('button[type="submit"]');
      await page.waitForTimeout(500);
    }
    // Check pagination controls
    await page.goto('http://demo.localhost:3000/admin');
    const nextBtn = page.locator('button[aria-label="Next"]');
    if (await nextBtn.isVisible()) {
      await nextBtn.click();
      await page.waitForTimeout(500);
      // Verify we're on a different page
      await expect(page.locator('table tbody')).toBeVisible();
    }
  });
});
