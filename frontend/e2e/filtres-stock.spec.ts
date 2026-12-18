import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi } from "./fixtures";

/**
 * Filtres du stock (prompt 50, bloc F, ADR 0150) : avec vingt catégories, la ligne des
 * quatre états ne déborde pas à 360 px ; « Catégorie ▾ » ouvre une liste avec recherche ;
 * « Épuisés » se combine avec une catégorie ; l'ancien lien `?filter=<catégorie>` marche.
 */
test.describe.configure({ timeout: 120_000 });

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function noAxeViolation(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

test("vingt catégories, une ligne d'états, une liste qui se cherche", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 5);
  const created: { id: string; name: string }[] = [];
  for (let index = 1; index <= 20; index += 1) {
    created.push(
      (await client.post("/categories", { name: `Famille ${marker} ${index}` })) as {
        id: string;
        name: string;
      },
    );
  }
  const drinks = created[0]!;
  await login(page);
  await page.goto("/products");

  const row = page.getByRole("group", { name: "Filtrer les articles" });
  await expect(row.getByRole("button")).toHaveCount(4);
  const pageOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(pageOverflow).toBeLessThanOrEqual(0);
  // Une seule ligne : toutes les puces ont le même haut.
  const tops = await row
    .getByRole("button")
    .evaluateAll((buttons) => buttons.map((b) => b.getBoundingClientRect().top));
  expect(new Set(tops).size).toBe(1);

  await row.getByRole("button", { name: /^Épuisés/ }).click();
  await page.getByRole("button", { name: "Catégorie", exact: true }).click();
  await page.getByRole("searchbox", { name: "Chercher une catégorie" }).fill(`famille ${marker} 1`);
  await page.getByRole("button", { name: drinks.name, exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`category=${drinks.id}`));
  await expect(page).toHaveURL(/filter=out/);
  await expect(page.getByText(`Catégorie : ${drinks.name}`)).toBeVisible();
  await noAxeViolation(page);

  await page.getByRole("button", { name: `Retirer le filtre Catégorie : ${drinks.name}` }).click();
  await expect(page).not.toHaveURL(/category=/);
  await expect(page).toHaveURL(/filter=out/);

  // Ancien favori : la catégorie dans `filter`.
  await page.goto(`/products?filter=${drinks.id}`);
  await expect(page.getByText(`Catégorie : ${drinks.name}`)).toBeVisible();
  await expect(row.getByRole("button", { name: "Tous" })).toHaveAttribute("aria-pressed", "true");
});
