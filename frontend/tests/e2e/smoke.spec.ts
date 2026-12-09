import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

test.describe('StackForge E2E Smoke & Accessibility Gate', () => {
  test('loads Match Room, seeds/views players, switches tabs, and passes critical/serious axe checks', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => {
      consoleErrors.push(err.message);
    });

    const nav = page.locator('nav.nav-tabs');
    await page.goto('/');
    await expect(page.getByText('StackForge', { exact: true })).toBeVisible({ timeout: 15_000 });
    await expect(nav.getByRole('button', { name: /^Match Room/i })).toBeVisible({ timeout: 15_000 });

    const scanMainView = async () => {
      const results = await new AxeBuilder({ page }).analyze();
      const serious = results.violations.filter((v) =>
        ['critical', 'serious'].includes(v.impact || ''),
      );
      return serious.map((v) => ({
        id: v.id,
        impact: v.impact,
        nodes: v.nodes.map((n) => ({ html: n.html, summary: n.failureSummary })),
      }));
    };

    // Match Room initial view check
    expect(await scanMainView()).toEqual([]);

    // Navigate to Players tab and seed demo players if empty
    await nav.getByRole('button', { name: /^Players/i }).click();
    const seedBtn = page.getByRole('button', { name: /Seed 10 Demo Players/i });
    if (await seedBtn.isVisible().catch(() => false)) {
      await seedBtn.click();
      await expect(page.getByText(/Kairo/i).first()).toBeVisible({ timeout: 10_000 });
    }
    expect(await scanMainView()).toEqual([]);

    // Navigate across all app tabs and run axe-core checks on each
    for (const tabRegex of [
      /^Dashboard/i,
      /^Community/i,
      /^Player Stats/i,
      /^Ratings/i,
      /^Growth/i,
      /^Demos/i,
      /^Player Cards/i,
      /^Trust Watch/i,
      /^Ops & Keys/i,
    ]) {
      await nav.getByRole('button', { name: tabRegex }).click();
      await expect(page.locator('main')).toBeVisible();
      expect(await scanMainView()).toEqual([]);
    }

    await expect(page.getByText(/Data Provided by Leetify/i)).toBeVisible();

    expect(consoleErrors).toEqual([]);
  });
});
