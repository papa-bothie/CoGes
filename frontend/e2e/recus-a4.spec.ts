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
 * Reçu de règlement et pièce de paiement fournisseur en A4 (correctif des blocs R et E) :
 * le choix « Petit ticket / A4 » s'écrit dans l'adresse, l'aperçu devient la feuille A4
 * (tableau des factures ou des livraisons réglées), l'impression suit le format choisi
 * et le PDF demandé est celui de l'écran. Sur un téléphone de 360 px et sur ordinateur,
 * avec axe.
 */
test.describe.configure({ timeout: 120_000 });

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

/** Choisit l'A4, vérifie l'adresse, le style d'impression et le PDF demandé. */
async function chooseA4(page: Page, pdfPath: RegExp) {
  const group = page.getByRole("group", { name: "Format" });
  await group.getByRole("button", { name: "Format A4" }).click();
  await expect(page).toHaveURL(/\?format=a4$/);
  await expect(group.getByRole("button", { name: "Format A4" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect
    .poll(() =>
      page.evaluate(() =>
        [...document.querySelectorAll("style")].some((node) =>
          node.textContent?.includes("size: A4"),
        ),
      ),
    )
    .toBe(true);
  const asked = page.waitForRequest((request) => pdfPath.test(new URL(request.url()).pathname));
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Télécharger le PDF" }).click();
  expect(new URL((await asked).url()).searchParams.get("format")).toBe("a4");
  await download;
}

async function customerReceipt(client: ManagerApi) {
  const customer = await customerWithCredit(client);
  const product = await stockedProduct(client, { stock: "50" });
  const debts: string[] = [];
  for (const qty of ["4", "3"]) {
    const sale = (await client.post("/sales", { customer_id: customer.id })) as { id: string };
    await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty, discount: "0" });
    const confirmed = (await client.post(`/sales/${sale.id}/confirm`, {
      paid_amount: "0",
      method: "cash",
    })) as { debt: { id: string; amount: string } };
    debts.push(confirmed.debt.id);
  }
  const settled = (await client.post("/settlements", {
    direction: "inflow",
    parts: [{ method: "cash", amount: "1500" }],
    allocations: debts.map((debt) => ({ debt_id: debt, amount: "750" })),
  })) as { id: string };
  return { customer, settlementId: settled.id };
}

async function supplierSlip(client: ManagerApi) {
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = (await client.post("/suppliers", { name: `Grossiste ${marker}` })) as {
    id: string;
    name: string;
  };
  const rice = await stockedProduct(client, { stock: "1", name: `Riz ${marker}` });
  await client.post("/inventory/deliveries", {
    supplier_id: supplier.id,
    lines: [{ product_id: rice.id, qty: "10", unit_cost: "1000" }],
    payment_mode: "later",
  });
  const open = (await client.get(`/analytics/suppliers/${supplier.id}/open-deliveries`)) as {
    items: { debt_id: string }[];
  };
  const paid = (await client.post("/settlements", {
    direction: "outflow",
    parts: [{ method: "cash", amount: "4000" }],
    allocations: [{ debt_id: open.items[0]!.debt_id, amount: "4000" }],
  })) as { id: string };
  return { supplier, settlementId: paid.id };
}

for (const viewport of [
  { width: 360, height: 780 },
  { width: 1280, height: 900 },
]) {
  test.describe(`${viewport.width} px`, () => {
    test.use({ viewport });

    test("reçu de règlement : choisir l'A4, l'imprimer et le télécharger", async ({
      page,
      request,
    }) => {
      const { customer, settlementId } = await customerReceipt(await managerApi(request));
      await login(page);
      await page.goto(`/finance/receipts/${settlementId}?format=ticket`);
      const receipt = page.getByRole("article", { name: /^Reçu n° \d+$/ });
      await expect(receipt.getByText(`Client : ${customer.name}`)).toBeVisible();
      await chooseA4(page, /\/settlements\/[^/]+\/receipt\/pdf$/);

      await expect(receipt.getByText("REÇU", { exact: true })).toBeVisible();
      await expect(receipt.getByText(/^RG-\d{6}$/)).toBeVisible();
      await expect(receipt.getByText(customer.name, { exact: true })).toBeVisible();
      await expect(receipt.getByTestId("settlement-line")).toHaveCount(2);
      await expect(receipt.getByText("Montant reçu").locator("..")).toContainText(/1\s500\sF/);
      await checkPage(page);
    });

    test("pièce de paiement : choisir l'A4, l'imprimer et la télécharger", async ({
      page,
      request,
    }) => {
      const { supplier, settlementId } = await supplierSlip(await managerApi(request));
      await login(page);
      await page.goto(`/finance/payments/${settlementId}?format=ticket`);
      const slip = page.getByRole("article", { name: /^Paiement n° \d+$/ });
      await expect(slip.getByText(`Fournisseur : ${supplier.name}`)).toBeVisible();
      await chooseA4(page, /\/settlements\/[^/]+\/payment-slip\/pdf$/);

      await expect(slip.getByText(/^PF-\d{6}$/)).toBeVisible();
      await expect(slip.getByText(supplier.name, { exact: true })).toBeVisible();
      await expect(slip.getByTestId("settlement-line")).toHaveCount(1);
      await expect(slip.getByText("Reste à payer après ce paiement").locator("..")).toContainText(
        /6\s000\sF/,
      );
      await checkPage(page);
    });
  });
}
