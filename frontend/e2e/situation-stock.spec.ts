import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";

import { loginThroughUi, managerApi, stockedProduct, type Credentials } from "./fixtures";

/**
 * « Imprimer la situation du stock » (prompt 54, bloc S, ADR 0160), sur un téléphone de
 * 360 px, en clair et en sombre, axe compris : depuis Stock (lieu, catégorie, état, sans les
 * valeurs), depuis la page Dépôt et depuis Réglages → Fichiers.
 */
test.describe.configure({ mode: "serial", timeout: 120_000 });

const SHOP: Credentials = {
  slug: "depot-e2e",
  email: "gerant@depot-e2e.example.com",
  password: process.env.E2E_PASSWORD ?? "demo-coges-2026",
};
const CATEGORY = `Situation ${Date.now().toString(36)}`;

async function open(page: Page) {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/login");
  await loginThroughUi(page, SHOP);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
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
async function printed(page: Page, dialog: Locator, format: "PDF" | "Excel") {
  const [request, download] = await Promise.all([
    page.waitForRequest(/\/analytics\/stock\/(pdf|xlsx)/),
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: `Exporter en ${format}` }).click(),
  ]);
  return { query: new URL(request.url()).searchParams, name: download.suggestedFilename() };
}

const button = (page: Page) => page.getByRole("button", { name: "Imprimer la situation du stock" });

test.beforeAll(async ({ request }) => {
  const client = await managerApi(request, SHOP);
  const places = (await client.get("/inventory/locations?page_size=100")) as {
    items: { kind: string; is_active: boolean }[];
  };
  if (!places.items.some((item) => item.kind === "reserve" && item.is_active)) {
    await client.post("/inventory/locations/reserve", {});
  }
  const product = await stockedProduct(client, { stock: "5", price: "2500" });
  const category = await client.post("/categories", { name: CATEGORY });
  await client.patch(`/products/${product.id}`, { category_id: category.id });
});

test("depuis Stock : des choix, puis le PDF et l'Excel les suivent", async ({ page }) => {
  await open(page);
  await page.goto("/products");
  await button(page).click();
  const dialog = page.getByRole("dialog", { name: "Situation du stock" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "En boutique" }).click();
  await dialog.getByRole("button", { name: "Des catégories" }).click();
  await expect(dialog.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
  await clean(page);
  await dialog.getByRole("combobox", { name: "Choisir une catégorie" }).fill(CATEGORY);
  await dialog.getByText(CATEGORY, { exact: true }).click();
  await dialog.getByLabel("Seulement les articles en stock").check();
  await dialog.getByRole("button", { name: "Sans les valeurs" }).click();
  await clean(page);
  // Chaque commande se touche au doigt : 44 px au moins, 48 pour les boutons du document.
  for (const name of ["Exporter en PDF", "Exporter en Excel"]) {
    const box = await dialog.getByRole("button", { name }).boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(48);
  }

  for (const format of ["PDF", "Excel"] as const) {
    const file = await printed(page, dialog, format);
    expect(file.name).toMatch(/^Stock-boutique-\d{4}-.+\.(pdf|xlsx)$/);
    expect(file.query.get("location")).toBe("store");
    expect(file.query.getAll("category_id")).toHaveLength(1);
    expect(file.query.get("in_stock")).toBe("true");
    expect(file.query.get("values")).toBe("false");
  }
});

test("depuis la page Dépôt : le lieu est déjà fixé", async ({ page }) => {
  await open(page);
  await page.goto("/inventory/depot");
  await button(page).click();
  const dialog = page.getByRole("dialog", { name: "Situation du stock" });
  await expect(dialog.getByRole("button", { name: "Tout", exact: true })).toHaveCount(0);
  await expect(dialog.getByRole("checkbox")).toHaveCount(0);
  const file = await printed(page, dialog, "PDF");
  expect(file.name).toMatch(/^Stock-depot-/);
  await clean(page);
});

test("depuis Réglages → Fichiers", async ({ page }) => {
  await open(page);
  await page.goto("/settings/files");
  await button(page).click();
  const dialog = page.getByRole("dialog", { name: "Situation du stock" });
  const file = await printed(page, dialog, "Excel");
  expect(file.name).toMatch(/^Stock-boutique-et-depot-.+\.xlsx$/);
});
