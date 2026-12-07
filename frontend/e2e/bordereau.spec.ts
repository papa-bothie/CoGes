import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Livraison en plusieurs fois, comme le bordereau papier (ADR 0139), sur un téléphone :
 * 100 sacs vendus → un bon de 60 livré avec des réserves → « Livrer le reste » → 40 →
 * la vente est livrée, plus aucun bon à faire.
 */
test.describe.configure({ timeout: 180_000 });
test.use({ viewport: { width: 360, height: 760 } });

async function noHorizontalScroll(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
}

async function axe(page: Page) {
  await page.mouse.move(0, 0);
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 15_000 });
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(result.violations).toEqual([]);
}

async function deliver(page: Page, reservations?: string) {
  await page.getByRole("button", { name: "Livré", exact: true }).click();
  await page.getByRole("textbox", { name: "Reçu par" }).fill("Chef de chantier");
  if (reservations)
    await page
      .getByRole("textbox", { name: "Réserves sur la livraison (facultatif)" })
      .fill(reservations);
  await page.getByRole("button", { name: "Confirmer la livraison" }).click();
  await expect(page.getByText("Livré", { exact: true })).toBeVisible();
}

test("100 sacs : un bon de 60, puis « Livrer le reste » de 40", async ({ page, request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "150", price: "1000" });
  const sale = await client.post("/sales", {});
  await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty: "100" });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "100000", method: "cash" });

  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  // 1. Le bon prérempli avec tout le reste : on n'en livre que 60 aujourd'hui.
  await page.goto(`/sales/${sale.id}`);
  await page.getByRole("button", { name: "Bon de livraison", exact: true }).click();
  await expect(page.getByRole("heading", { name: /Bon de livraison n° \d+/ })).toBeVisible({
    timeout: 30_000,
  });
  const delivered = page.getByRole("textbox", { name: `Quantité livrée de ${product.name}` });
  await expect(delivered).toHaveValue("100");
  for (const column of ["Description", "Qté commandée", "Qté livrée", "Reste à livrer"])
    await expect(page.getByRole("columnheader", { name: column })).toBeVisible();
  await delivered.fill("60");
  await page
    .getByRole("textbox", { name: `Observation pour ${product.name}` })
    .fill("Sacs du dessus");
  await page.getByRole("button", { name: "Enregistrer les quantités" }).click();
  await expect(page.getByText("Quantités enregistrées.")).toBeVisible();
  const row = page.getByRole("row", { name: new RegExp(product.name) });
  await expect(row.getByRole("cell").nth(3)).toHaveText("40");
  await noHorizontalScroll(page);
  await axe(page);

  // Plus que le reste : le serveur dit ce qui reste permis.
  await delivered.fill("120");
  await page.getByRole("button", { name: "Enregistrer les quantités" }).click();
  await expect(page.getByText("Il en reste 100 à livrer au plus.")).toBeVisible();
  await delivered.fill("60");
  await page.getByRole("button", { name: "Enregistrer les quantités" }).click();
  await expect(page.getByText("Quantités enregistrées.")).toBeVisible();

  // 2. Livré, avec des réserves du client.
  await deliver(page, "Deux sacs déchirés");
  await expect(page.getByText("Deux sacs déchirés")).toBeVisible();
  await expect(delivered).toHaveCount(0);

  // 3. La vente est partiellement livrée ; « Livrer le reste » reprend les 40.
  await page.getByRole("link", { name: /^Vente n° \d+$/ }).click();
  await expect(page.getByText("Partiellement livrée")).toBeVisible();
  await axe(page);
  await page.getByRole("button", { name: "Livrer le reste" }).click();
  await expect(page.getByRole("heading", { name: /Bon de livraison n° \d+/ })).toBeVisible({
    timeout: 30_000,
  });
  await expect(
    page.getByRole("textbox", { name: `Quantité livrée de ${product.name}` }),
  ).toHaveValue("40");
  await deliver(page);

  // 4. Tout est livré : la vente le dit, plus de bon à faire ; les deux bons restent.
  await page.getByRole("link", { name: /^Vente n° \d+$/ }).click();
  await expect(page.getByText("Livrée", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Bon de livraison n° \d+/ })).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Livrer le reste" })).toHaveCount(0);
  await noHorizontalScroll(page);

  // 5. Dans la liste des ventes aussi.
  await page.goto("/sales");
  await expect(page.getByText("Livrée", { exact: true }).first()).toBeVisible();
});
