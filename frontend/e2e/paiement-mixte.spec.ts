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
 * Paiement mixte (prompt 47, bloc M ; ADR 0141), sur un téléphone de 360 px : une vente
 * payée en espèces et Wave, puis un client qui règle sa dette en deux moyens. Le serveur
 * garde un paiement par moyen.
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

type Payment = { method: string; amount: string; direction: string; cancelled: boolean };

async function salePayments(client: ManagerApi, saleId: string) {
  const sale = (await client.get(`/sales/${saleId}`)) as { payments: Payment[] };
  return sale.payments
    .filter((payment) => payment.direction === "inflow" && !payment.cancelled)
    .map((payment) => [payment.method, payment.amount])
    .sort();
}

test("une vente de 3 000 F payée 1 000 F en espèces et 2 000 F par Wave", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "10" });
  await login(page);
  await page.goto("/sales/new");
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(product.name);
  for (let tap = 0; tap < 3; tap += 1) {
    await page.getByRole("button", { name: `Ajouter ${product.name}` }).click();
    await expect(page.getByRole("textbox", { name: `Quantité de ${product.name}` })).toHaveValue(
      String(tap + 1),
    );
  }
  await page.waitForLoadState("networkidle");

  await page.getByRole("button", { name: "Payer avec plusieurs moyens" }).click();
  const cash = page.getByLabel("Montant en Espèces");
  await expect(cash).toHaveValue("3000");
  await cash.fill("1000");
  await expect(page.getByText(/^Reste 2\s000\sF à répartir$/)).toBeVisible();
  await page.getByRole("button", { name: "Ajouter un moyen" }).click();
  await page.getByLabel("Moyen 2").selectOption("wave");
  await page.getByLabel("Montant en Wave").fill("2000");
  await expect(page.getByText("Tout est couvert")).toBeVisible();
  await page.getByLabel("Le client donne en espèces").fill("5000");
  await expect(page.getByRole("status").filter({ hasText: "4 000" })).toBeVisible();
  await checkPage(page);

  await page.getByRole("button", { name: /^Encaisser 3\s000\sF$/ }).click();
  await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible();
  await expect(page.getByText("Payé en espèces et wave")).toBeVisible();
  const receipt = await page.getByRole("link", { name: "Imprimer le reçu" }).getAttribute("href");
  const saleId = receipt!.split("/")[2] ?? "";
  expect(await salePayments(client, saleId)).toEqual([
    ["cash", "1000.00"],
    ["wave", "2000.00"],
  ]);
});

test("un client règle 7 000 F de dette : 3 000 F en espèces et 4 000 F par Orange Money", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const customer = await customerWithCredit(client);
  const product = await stockedProduct(client, { stock: "50" });
  const sale = await client.post("/sales", { customer_id: customer.id });
  await client.post(`/sales/${sale.id}/items`, {
    product_id: product.id,
    qty: "7",
    discount: "0",
  });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "0", method: "cash" });
  await login(page);

  await page.goto(`/finance/collect?customer=${customer.id}`);
  const panel = page.getByRole("region", { name: customer.name });
  await panel.getByLabel("Combien il paie ?").fill("7000");
  await panel.getByRole("button", { name: "Payer avec plusieurs moyens" }).click();
  await panel.getByLabel("Montant en Espèces").fill("3000");
  await expect(panel.getByText(/^Les moyens font 3\s000\sF, pas 7\s000\sF$/)).toBeVisible();
  await expect(panel.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();
  await panel.getByRole("button", { name: "Ajouter un moyen" }).click();
  await panel.getByLabel("Moyen 2").selectOption("orange_money");
  await panel.getByLabel("Montant en Orange Money").fill("4000");
  await expect(panel.getByText("Tout est couvert")).toBeVisible();
  await checkPage(page);

  await panel.getByRole("button", { name: /^Encaisser 7\s000\sF$/ }).click();
  await expect(page.getByText(/ne doit plus rien/)).toBeVisible();
  expect(await salePayments(client, sale.id)).toEqual([]);
  const left = (await client.get(`/analytics/customers/${customer.id}/open-invoices`)) as {
    items: unknown[];
  };
  expect(left.items).toEqual([]);
  const debts = (await client.get(`/debts?customer_id=${customer.id}`)) as {
    items: { status: string }[];
  };
  expect(debts.items.map((debt) => debt.status)).toEqual(["paid"]);
});
