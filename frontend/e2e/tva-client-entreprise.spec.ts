import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  E2E,
  emptyMyDrafts,
  loginThroughUi,
  managerApi,
  startWithEmptyCart,
  type ManagerApi,
} from "./fixtures";

/**
 * TVA ajoutée pour les clients entreprises (prompt 48, bloc V, ADR 0147). Mode « clients
 * entreprises » ; un client coché, avec NINEA et RC ; sur un téléphone de 360 px, la vente
 * d'un article à 10 000 F montre Total HT, TVA (18 %) et Total TTC à 11 800 F, s'encaisse au
 * TTC, et la facture A4 porte le NINEA et le RC. Axe sur la caisse et sur la facture.
 */
test.describe.configure({ timeout: 180_000, mode: "serial" });

const amount = (digits: string) => new RegExp(`${digits.replace(/ /g, "\\s")}\\sF`);

let before: Record<string, unknown> = {};

async function setMode(client: ManagerApi, mode: string | null) {
  const company = await client.get("/companies/me");
  const settings = { ...company.settings } as Record<string, unknown>;
  if (mode === null) Object.assign(settings, before);
  else settings.tax_mode = mode;
  await client.patch("/companies/me", { settings });
}

async function axe(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(results.violations).toEqual([]);
}

test.beforeAll(async ({ request }) => {
  const client = await managerApi(request, E2E);
  const company = await client.get("/companies/me");
  before = {
    tax_mode: company.settings.tax_mode ?? "all",
    tax_enabled: company.settings.tax_enabled ?? true,
  };
  await setMode(client, "business");
});

test.afterAll(async ({ request }) => {
  await setMode(await managerApi(request, E2E), null);
});

// « Nouvelle vente » reprend le brouillon du jour (ADR 0070) : celui qu'un autre parcours
// a laissé ajoutait ses lignes au total. Le panier est vidé avant, et rendu vide après.
test.afterEach(async ({ request }) => {
  await emptyMyDrafts(request);
});

test("vente à un client entreprise : HT, TVA, TTC, et facture A4 avec son NINEA", async ({
  browser,
  request,
}) => {
  const client = await managerApi(request, E2E);
  const marker = crypto.randomUUID().slice(0, 8);
  const product = await client.post("/products", {
    sku: `TVA-${marker}`,
    name: `Ciment TVA ${marker}`,
    unit_price: "10000",
    default_tax_rate: "0.18",
    tax_exempt: false,
  });
  await client.post("/inventory/movements", {
    product_id: product.id,
    type: "initial",
    qty_delta: "20",
    unit_cost: "7000",
  });
  const customer = await client.post("/customers", {
    name: `Bâtiment SARL ${marker}`,
    vat_liable: true,
    ninea: "0012345 2G3",
    trade_register: "SN-DKR-2024-B-1",
  });

  const context = await browser.newContext({ viewport: { width: 360, height: 780 } });
  const page = await context.newPage();
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  await startWithEmptyCart(page, request, `/sales/new?customer=${customer.id}`);
  await expect(page.getByText(customer.name).filter({ visible: true }).first()).toBeVisible();
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(product.name);
  await page.getByRole("button", { name: `Ajouter ${product.name}` }).click();

  const recap = page.getByTestId("vat-recap").filter({ visible: true });
  await expect(recap).toContainText("Total HT");
  await expect(recap).toContainText(amount("10 000"));
  await expect(recap).toContainText("TVA (18 %)");
  await expect(recap).toContainText(amount("1 800"));
  await expect(page.getByRole("switch", { name: /Avec TVA/ })).toBeChecked();
  await expect(page.getByText("Total TTC").filter({ visible: true }).first()).toBeVisible();
  await axe(page);

  // Décochée pour cette vente : le prix affiché, sans TVA ; recochée : 11 800 F.
  await page.getByRole("switch", { name: /Avec TVA/ }).click();
  await expect(page.getByRole("button", { name: /^Encaisser 10\s000\sF$/ })).toBeVisible();
  await page.getByRole("switch", { name: /Avec TVA/ }).click();
  await page.getByRole("button", { name: /^Encaisser 11\s800\sF$/ }).click();
  await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible();

  const sales = await client.get(`/sales?customer_id=${customer.id}`);
  const saleId = sales.items[0].id as string;
  await page.goto(`/sales/${saleId}/receipt?format=a4`);
  const invoice = page.getByRole("article").filter({ visible: true }).first();
  await expect(invoice).toContainText("Total HT");
  await expect(invoice).toContainText("TVA (18 %)");
  await expect(invoice).toContainText("Total TTC");
  await expect(invoice).toContainText(amount("11 800"));
  await expect(invoice).toContainText("NINEA 0012345 2G3");
  await expect(invoice).toContainText("RC SN-DKR-2024-B-1");
  await axe(page);
  await context.close();
});
