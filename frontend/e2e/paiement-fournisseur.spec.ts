import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Payer un fournisseur livraison par livraison (prompt 47, bloc E ; ADR 0144), sur un
 * téléphone de 360 px : on décoche une livraison, on paie l'autre, la pièce `PF-…` se
 * lit et se télécharge, se retrouve sur la fiche, et le relevé du fournisseur s'ouvre.
 */
test.describe.configure({ timeout: 120_000 });
test.use({ viewport: { width: 360, height: 780 } });

async function login(page: Page) {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function checkPage(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(audit.violations).toEqual([]);
}

test("payer une livraison sur deux donne une pièce PF, retrouvée sur la fiche", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = (await client.post("/suppliers", { name: `Grossiste ${marker}` })) as {
    id: string;
    name: string;
  };
  const rice = await stockedProduct(client, { stock: "1", name: `Riz ${marker}` });
  const sugar = await stockedProduct(client, { stock: "1", name: `Sucre ${marker}` });
  for (const [product, qty, cost] of [
    [rice, "10", "1000"],
    [sugar, "4", "500"],
  ] as const) {
    await client.post("/inventory/deliveries", {
      supplier_id: supplier.id,
      lines: [{ product_id: product.id, qty, unit_cost: cost }],
      payment_mode: "later",
    });
  }
  await login(page);

  await page.goto(`/finance/pay?supplier=${supplier.id}`);
  const panel = page.getByRole("region", { name: supplier.name });
  await expect(panel.getByText("Ses livraisons à payer")).toBeVisible();
  await panel.getByRole("checkbox", { name: "Payer Livraison : Riz" }).uncheck();
  await expect(panel.getByLabel("Combien vous payez ?")).toHaveValue("2000");
  await checkPage(page);
  await panel.getByRole("button", { name: /^Payer 2\s000\sF$/ }).click();
  await expect(panel.getByRole("link", { name: "Voir la pièce" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "Télécharger le PDF" })).toBeVisible();
  // La livraison de riz reste à payer, entière.
  await expect(panel.getByRole("checkbox", { name: "Payer Livraison : Riz" })).toBeVisible();
  await panel.getByRole("link", { name: "Voir la pièce" }).click();

  const slip = page.getByRole("article", { name: /^Paiement n° \d+$/ });
  await expect(slip).toBeVisible();
  await expect(slip.getByText(`Fournisseur : ${supplier.name}`)).toBeVisible();
  await expect(slip.getByText(/^2\s000\sF$/).first()).toBeVisible();
  await expect(slip.getByText(/^10\s000\sF$/).first()).toBeVisible();
  await checkPage(page);

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Télécharger le PDF" }).click();
  expect((await download).suggestedFilename()).toMatch(/^Paiement-PF-\d{6}.*\.pdf$/);

  await page.getByRole("link", { name: "Retour à la fiche" }).click();
  await page.getByRole("tab", { name: "Pièces de paiement" }).click();
  await expect(page.getByRole("link", { name: /Paiement n° \d+/ }).first()).toBeVisible();
  await checkPage(page);

  await page.getByRole("link", { name: "Relevé du fournisseur" }).click();
  await expect(
    page.getByRole("heading", { name: `Relevé du fournisseur ${supplier.name}` }),
  ).toBeVisible();
  // La feuille à imprimer répète la ligne : on lit celle de l'écran.
  const screenView = page.getByRole("region", { name: "Relevé du fournisseur" });
  await expect(screenView.getByText(/^Paiement Espèces \(livraison du /)).toBeVisible();
  await expect(screenView.getByText(/^Reste à payer au /).locator("..")).toContainText(
    /10\s000\sF/,
  );
  await checkPage(page);
  const statement = page.waitForEvent("download");
  await page.getByRole("button", { name: "Télécharger le PDF" }).click();
  expect((await statement).suggestedFilename()).toMatch(/^Releve-fournisseur-.*\.pdf$/);
});
