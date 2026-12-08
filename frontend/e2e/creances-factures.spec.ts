import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  customerWithCredit,
  E2E,
  loginThroughUi,
  managerApi,
  stockedProduct,
  type ManagerApi,
} from "./fixtures";

/**
 * Encaisser facture par facture (prompt 47, bloc S ; ADR 0140), sur un téléphone de
 * 360 px : un client a deux factures, on ne règle que la plus récente.
 */
test.describe.configure({ timeout: 90_000 });

async function login(page: Page) {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

/** Vente à crédit de `qty` articles à 1 000 F, rien payé. */
async function creditSale(client: ManagerApi, customerId: string, qty: string) {
  const product = await stockedProduct(client, { stock: "50" });
  const sale = await client.post("/sales", { customer_id: customerId });
  await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty, discount: "0" });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "0", method: "cash" });
  return sale as { id: string; sale_no: string };
}

const invoiceNo = (saleNo: string) => String(Number(saleNo.split("-").pop()));

test("ne cocher que la plus récente de deux factures : l'autre reste due", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 360, height: 780 });
  const client = await managerApi(request);
  const customer = await customerWithCredit(client);
  const older = await creditSale(client, customer.id, "4");
  const newer = await creditSale(client, customer.id, "3");
  await login(page);

  await page.goto(`/finance/collect?customer=${customer.id}`);
  const panel = page.getByRole("region", { name: customer.name });
  await expect(panel.getByRole("heading", { level: 2, name: customer.name })).toBeVisible();
  const olderBox = panel.getByRole("checkbox", {
    name: `Régler Facture n° ${invoiceNo(older.sale_no)}`,
  });
  await expect(olderBox).toBeChecked();
  await expect(
    panel.getByRole("checkbox", { name: `Régler Facture n° ${invoiceNo(newer.sale_no)}` }),
  ).toBeChecked();

  // Décocher l'ancienne : le montant proposé devient le reste de la récente.
  await olderBox.uncheck();
  await expect(panel.getByLabel("Combien il paie ?")).toHaveValue("3000");
  await expect(panel.getByText(/^reçoit 3\s000\sF$/)).toBeVisible();

  await page.setViewportSize({ width: 360, height: 780 });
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

  await panel.getByRole("button", { name: /^Encaisser 3\s000\sF$/ }).click();
  await expect(panel.getByText(/^3\s000\sF reçus\. Il reste 4\s000\sF\.$/)).toBeVisible();

  // Côté serveur : la récente est soldée, l'ancienne n'a rien reçu.
  const left = (await client.get(`/analytics/customers/${customer.id}/open-invoices`)) as {
    items: { sale_id: string; balance: string; amount_paid: string }[];
  };
  expect(left.items.map((row) => [row.sale_id, row.balance, row.amount_paid])).toEqual([
    [older.id, "4000.00", "0.00"],
  ]);
});
