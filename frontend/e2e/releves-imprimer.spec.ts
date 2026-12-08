import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  customerWithCredit,
  E2E,
  loginThroughUi,
  managerApi,
  type ManagerApi,
  stockedProduct,
} from "./fixtures";

/**
 * « Imprimer » sur les relevés client et fournisseur (complément des ADR 0143 et 0144) :
 * le bouton lance l'impression ; en média `print`, les champs de date et les boutons
 * disparaissent et la feuille A4 (en-tête de la boutique, période, soldes, mouvements)
 * paraît seule, numérotée par `@page`. Sur un téléphone de 360 px et sur ordinateur,
 * avec axe à l'écran.
 */
test.describe.configure({ timeout: 120_000 });

async function login(page: Page) {
  // `window.print` ouvrirait la fenêtre du système : on compte les appels.
  await page.addInitScript(() => {
    (window as unknown as { printed: number }).printed = 0;
    window.print = () => {
      (window as unknown as { printed: number }).printed += 1;
    };
  });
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

/** Imprime, puis vérifie ce que montre le média `print`. */
async function printAndCheck(page: Page, title: string, party: string) {
  const sheet = page.getByTestId("statement-sheet");
  await expect(sheet).toBeHidden();
  await page.getByRole("button", { name: "Imprimer" }).click();
  expect(await page.evaluate(() => (window as unknown as { printed: number }).printed)).toBe(1);
  const pageRule = await page.evaluate(() =>
    [...document.querySelectorAll("style")].some(
      (node) =>
        node.textContent?.includes("size: A4") && node.textContent.includes("counter(page)"),
    ),
  );
  expect(pageRule).toBe(true);

  await page.emulateMedia({ media: "print" });
  await expect(sheet).toBeVisible();
  const dates = page.locator('input[type="date"]');
  await expect(dates).toHaveCount(2);
  for (const field of await dates.all()) await expect(field).toBeHidden();
  await expect(page.getByRole("button", { name: "Imprimer" })).toBeHidden();
  await expect(page.getByRole("button", { name: "Télécharger le PDF" })).toBeHidden();
  await expect(sheet.getByText(title)).toBeVisible();
  await expect(sheet.getByText(party, { exact: true })).toBeVisible();
  await expect(sheet.getByText("Solde au début").first()).toBeVisible();
  await expect(sheet.getByTestId("statement-sheet-line").first()).toBeVisible();
  await page.emulateMedia({ media: "screen" });
  await expect(sheet).toBeHidden();
}

async function customerWithInvoice(client: ManagerApi) {
  const customer = await customerWithCredit(client);
  const product = await stockedProduct(client, { stock: "20" });
  const sale = (await client.post("/sales", { customer_id: customer.id })) as { id: string };
  await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty: "3", discount: "0" });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "0", method: "cash" });
  return customer;
}

async function supplierWithDelivery(client: ManagerApi) {
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = (await client.post("/suppliers", { name: `Grossiste ${marker}` })) as {
    id: string;
    name: string;
  };
  const rice = await stockedProduct(client, { stock: "1", name: `Riz ${marker}` });
  await client.post("/inventory/deliveries", {
    supplier_id: supplier.id,
    lines: [{ product_id: rice.id, qty: "5", unit_cost: "1000" }],
    payment_mode: "later",
  });
  return supplier;
}

for (const viewport of [
  { width: 360, height: 780 },
  { width: 1280, height: 900 },
]) {
  test.describe(`${viewport.width} px`, () => {
    test.use({ viewport });

    test("relevé d'un client : imprimer la feuille A4", async ({ page, request }) => {
      const customer = await customerWithInvoice(await managerApi(request));
      await login(page);
      await page.goto(`/customers/${customer.id}/statement`);
      await expect(
        page.getByRole("heading", { name: `Relevé de compte de ${customer.name}` }),
      ).toBeVisible();
      await checkPage(page);
      await printAndCheck(page, "RELEVÉ DE COMPTE", customer.name);
    });

    test("relevé d'un fournisseur : imprimer la feuille A4", async ({ page, request }) => {
      const supplier = await supplierWithDelivery(await managerApi(request));
      await login(page);
      await page.goto(`/suppliers/${supplier.id}/statement`);
      await expect(
        page.getByRole("heading", { name: `Relevé du fournisseur ${supplier.name}` }),
      ).toBeVisible();
      await checkPage(page);
      await printAndCheck(page, "RELEVÉ FOURNISSEUR", supplier.name);
    });
  });
}
