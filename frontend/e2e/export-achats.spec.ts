import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";

import { loginThroughUi, managerApi, stockedProduct, type Credentials } from "./fixtures";

/**
 * « Exporter les achats » (prompt 54, bloc A, ADR 0161), sur un téléphone de 360 px, en
 * clair et en sombre, axe compris : depuis la liste des fournisseurs (fournisseur, lieu,
 * statut), depuis une fiche et depuis Réglages → Fichiers.
 */
test.describe.configure({ mode: "serial", timeout: 120_000 });

const SHOP: Credentials = {
  slug: "depot-e2e",
  email: "gerant@depot-e2e.example.com",
  password: process.env.E2E_PASSWORD ?? "demo-coges-2026",
};
const SUPPLIER = `Achats ${Date.now().toString(36)}`;
let supplierId = "";
let deliveryNo = "";

async function open(page: Page, path: string) {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/login");
  await loginThroughUi(page, SHOP);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto(path);
}

async function clean(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      results.violations.flatMap((violation) => violation.nodes.map((node) => node.html)),
      scheme,
    ).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: "light" });
}

/** Le document demandé : l'adresse appelée et le nom du fichier reçu. */
async function exported(page: Page, dialog: Locator, format: "PDF" | "Excel") {
  const [request, download] = await Promise.all([
    page.waitForRequest(/\/analytics\/purchases\/(pdf|xlsx)/),
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: `Exporter en ${format}` }).click(),
  ]);
  return { query: new URL(request.url()).searchParams, name: download.suggestedFilename() };
}

test.beforeAll(async ({ request }) => {
  const client = await managerApi(request, SHOP);
  const places = (await client.get("/inventory/locations?page_size=100")) as {
    items: { kind: string; is_active: boolean }[];
  };
  if (!places.items.some((item) => item.kind === "reserve" && item.is_active)) {
    await client.post("/inventory/locations/reserve", {});
  }
  const product = await stockedProduct(client, { stock: "1", price: "2500" });
  supplierId = String((await client.post("/suppliers", { name: SUPPLIER })).id);
  const delivery = await client.post("/inventory/deliveries", {
    supplier_id: supplierId,
    lines: [{ product_id: product.id, qty: "4", unit_cost: "1500" }],
    payment_mode: "later",
  });
  deliveryNo = String(delivery.delivery_no);
});

test("depuis les fournisseurs : des choix, puis le PDF et l'Excel les suivent", async ({
  page,
}) => {
  await open(page, "/suppliers");
  await page.getByRole("button", { name: "Exporter les achats" }).click();
  const dialog = page.getByRole("dialog", { name: "Exporter les achats" });
  await dialog.getByRole("button", { name: "Choisir", exact: true }).click();
  await expect(dialog.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
  await clean(page);
  await dialog.getByRole("combobox", { name: "Chercher un fournisseur" }).fill(SUPPLIER);
  await dialog.getByRole("option", { name: SUPPLIER }).click();
  await dialog.getByRole("button", { name: "En boutique" }).click();
  await dialog.getByRole("button", { name: "À payer" }).click();
  await clean(page);
  for (const name of ["Exporter en PDF", "Exporter en Excel"]) {
    const box = await dialog.getByRole("button", { name }).boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(48);
  }
  for (const format of ["PDF", "Excel"] as const) {
    const file = await exported(page, dialog, format);
    expect(file.name).toMatch(/^Achats-\d{4}-\d{2}-01-au-.+\.(pdf|xlsx)$/);
    expect(file.query.getAll("supplier_id")).toEqual([supplierId]);
    expect(file.query.get("location")).toBe("store");
    expect(file.query.get("status")).toBe("due");
  }
});

test("depuis une fiche : ce fournisseur, et le numéro de sa livraison", async ({ page }) => {
  await open(page, `/suppliers/${supplierId}`);
  expect(deliveryNo).toMatch(/^LF-\d{6}$/);
  await expect(page.getByText(deliveryNo)).toBeVisible();
  await clean(page);
  await page.getByRole("button", { name: "Exporter ses livraisons" }).click();
  const dialog = page.getByRole("dialog", { name: `Livraisons de ${SUPPLIER}` });
  await expect(dialog.getByText("Quels fournisseurs ?")).toHaveCount(0);
  const file = await exported(page, dialog, "PDF");
  expect(file.query.getAll("supplier_id")).toEqual([supplierId]);
});

test("depuis Réglages → Fichiers", async ({ page }) => {
  await open(page, "/settings/files");
  await page.getByRole("button", { name: "Exporter les achats" }).click();
  const dialog = page.getByRole("dialog", { name: "Exporter les achats" });
  await clean(page);
  const file = await exported(page, dialog, "Excel");
  expect(file.name).toMatch(/^Achats-.+\.xlsx$/);
  expect(file.query.getAll("supplier_id")).toEqual([]);
});
