import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * « Annuler » après une suppression (prompt 50, bloc E, ADR 0150) : une catégorie vide se
 * supprime sans fenêtre et revient par « Annuler » ; une ligne de livraison aussi. Une
 * suppression non annulée est bien faite. À 360 px, axe compris.
 */
test.describe.configure({ timeout: 120_000 });

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

test("une catégorie supprimée revient par « Annuler »", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 5);
  const kept = `Épices ${marker}`;
  const gone = `Jouets ${marker}`;
  await client.post("/categories", { name: kept });
  await client.post("/categories", { name: gone });

  await login(page);
  await page.goto("/products/categories");
  const list = page.getByRole("list", { name: "Catégories" });

  await page.getByRole("button", { name: `Supprimer ${kept}` }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(list.getByText(kept, { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Annuler" }).click();
  await expect(list.getByText(kept, { exact: true })).toBeVisible();

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);

  // Sans « Annuler », la suppression tient, même après un rechargement.
  await page.getByRole("button", { name: `Supprimer ${gone}` }).click();
  await expect(list.getByText(gone, { exact: true })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("list", { name: "Catégories" }).getByText(kept)).toBeVisible();
  await expect(page.getByText(gone, { exact: true })).toHaveCount(0);
});

test("une ligne de livraison retirée revient par « Annuler »", async ({ page, request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "5", price: "500" });

  await login(page);
  await page.goto(`/inventory/receive?product=${product.id}`);
  const qty = page.getByLabel(`Quantité : ${product.name}`);
  await expect(qty).toBeVisible();
  await qty.fill("12");
  await page.getByRole("button", { name: `Retirer ${product.name}` }).click();
  await expect(qty).toHaveCount(0);
  await page.getByRole("button", { name: "Annuler" }).click();
  await expect(page.getByLabel(`Quantité : ${product.name}`)).toHaveValue("12");
});
