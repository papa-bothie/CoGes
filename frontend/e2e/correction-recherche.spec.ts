import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * « Corriger le stock » : trouver l'article tout de suite (prompt 50, bloc S, ADR 0150).
 * Recherche du serveur sans accent, douchette (code puis Entrée), aucun résultat, à 360 px.
 */
test.describe.configure({ timeout: 120_000 });

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

test("chercher sans accent, scanner à la douchette, ne rien trouver", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const coffee = await stockedProduct(client, { stock: "12", name: `Café Touba ${marker}` });
  const { barcode } = (await client.get(`/products/${coffee.id}`)) as { barcode: string };

  await login(page);
  await page.goto("/inventory/adjust");
  const search = page.getByRole("searchbox", { name: "Chercher un article" });

  // Sans accent ni majuscule, et l'article n'était pas dans les premiers chargés.
  await search.fill(`CAFE TOUBA ${marker}`);
  await page.getByRole("radio", { name: new RegExp(`Café Touba ${marker}`) }).click();
  await expect(page.getByLabel(`Quantité : Café Touba ${marker}`)).toBeVisible();

  // Douchette : le code puis Entrée choisit l'article, le curseur va sur la quantité.
  await search.fill("");
  await search.pressSequentially(barcode);
  await search.press("Enter");
  const qty = page.getByLabel(`Quantité : Café Touba ${marker}`);
  await expect(qty).toBeFocused();
  await expect(qty).toHaveAttribute("inputmode", "numeric");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);

  // La recherche du serveur est approchée (trigrammes) : un mot sans rien en commun.
  await search.fill("qxwzjvk");
  await expect(page.getByText("Aucun article ne correspond")).toBeVisible();
  await expect(page.getByRole("link", { name: "Créer l'article" })).toHaveAttribute(
    "href",
    "/products/new",
  );

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
});
