import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi } from "./fixtures";

/**
 * « Entrées et sorties » par jour, semaine ou mois (prompt 51, bloc P, ADR 0151), à 360 px :
 * une dépense d'hier se retrouve dans la semaine sous « Hier » avec le total du jour ;
 * « › » ne va jamais après aujourd'hui ; « ‹ » puis « › » revient ; l'ancien `?day=` marche.
 */
test.describe.configure({ timeout: 120_000 });

async function noAxeViolation(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

function dakarDay(offset: number): string {
  const now = new Date(Date.now() + offset * 86_400_000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Dakar" }).format(now);
}

test("une semaine groupée par jour, ‹ › et l'ancien lien d'un jour", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const category = await client.post("/expense-categories", {
    name: `Période ${marker}`,
    kind: "variable",
  });
  const yesterday = dakarDay(-1);
  await client.post("/expenses", {
    category_id: category.id,
    label: `Période ${marker}`,
    amount: "4321",
    spent_at: yesterday,
    payment: { method: "cash", paid_at: `${yesterday}T10:00:00+00:00` },
  });

  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  await page.goto("/finance/cash");
  await expect(page.getByRole("button", { name: "Jour d'après" })).toBeDisabled();
  await page.getByRole("button", { name: "Semaine", exact: true }).click();
  await expect(page).toHaveURL(/period=week/);
  await expect(page.getByText(/^Semaine du /)).toBeVisible();
  await expect(page.getByRole("button", { name: "Semaine d'après" })).toBeDisabled();

  // Hier est dans cette semaine, sauf un lundi : la semaine d'avant le contient alors.
  const isMonday = new Date(`${dakarDay(0)}T12:00:00Z`).getUTCDay() === 1;
  if (isMonday) await page.getByRole("button", { name: "Semaine d'avant" }).click();
  const yesterdayList = page.getByRole("list", { name: /^Entrées et sorties : / }).filter({
    hasText: `Dépense · Période ${marker}`,
  });
  await expect(yesterdayList).toBeVisible();
  await expect(
    page
      .getByRole("heading")
      .filter({ hasText: /Sorti \d/ })
      .first(),
  ).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await noAxeViolation(page);

  // ‹ puis › revient à la même semaine.
  const label = await page.getByText(/^Semaine du /).textContent();
  await page.getByRole("button", { name: "Semaine d'avant" }).click();
  await expect(page.getByText(/^Semaine du /)).not.toHaveText(label!);
  await page.getByRole("button", { name: "Semaine d'après" }).click();
  await expect(page.getByText(/^Semaine du /)).toHaveText(label!);

  await page.getByRole("button", { name: "Mois", exact: true }).click();
  await expect(page).toHaveURL(/period=month/);
  await expect(page.getByRole("button", { name: "Mois d'après" })).toBeDisabled();

  // L'ancien lien d'un jour.
  await page.goto(`/finance/cash?day=${yesterday}`);
  await expect(page.getByText("Hier", { exact: true })).toBeVisible();
  await expect(page.getByText(`Dépense · Période ${marker}`)).toBeVisible();
  await noAxeViolation(page);
});
