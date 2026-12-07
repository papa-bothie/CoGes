import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { customerWithCredit, E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Reçu de règlement (prompt 47, bloc R ; ADR 0142), sur un téléphone de 360 px : un
 * client règle sa facture, l'écran de succès mène au reçu numéroté, qui se retrouve sur
 * sa fiche et se télécharge en PDF.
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

test("un encaissement donne un reçu numéroté, retrouvé sur la fiche et en PDF", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const customer = await customerWithCredit(client);
  const product = await stockedProduct(client, { stock: "50" });
  const sale = await client.post("/sales", { customer_id: customer.id });
  await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty: "6", discount: "0" });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "0", method: "cash" });
  await login(page);

  await page.goto(`/finance/collect?customer=${customer.id}`);
  const panel = page.getByRole("region", { name: customer.name });
  await panel.getByLabel("Combien il paie ?").fill("4000");
  await panel.getByRole("button", { name: /^Encaisser 4\s000\sF$/ }).click();
  await expect(panel.getByRole("link", { name: "Voir le reçu" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "Télécharger le PDF" })).toBeVisible();
  await panel.getByRole("link", { name: "Voir le reçu" }).click();

  const receipt = page.getByRole("article", { name: /^Reçu n° \d+$/ });
  await expect(receipt).toBeVisible();
  await expect(receipt.getByText(`Client : ${customer.name}`)).toBeVisible();
  await expect(receipt.getByText(/^4\s000\sF$/).first()).toBeVisible();
  await expect(receipt.getByText(/^2\s000\sF$/).first()).toBeVisible();
  await checkPage(page);

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Télécharger le PDF" }).click();
  expect((await download).suggestedFilename()).toMatch(/^Recu-RG-\d{6}.*\.pdf$/);

  await page.getByRole("link", { name: "Retour à la fiche" }).click();
  await page.getByRole("tab", { name: "Ses reçus" }).click();
  await expect(page.getByRole("link", { name: /Reçu n° \d+/ }).first()).toBeVisible();
  await checkPage(page);
});
