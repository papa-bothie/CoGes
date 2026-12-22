import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, startWithEmptyCart, type ManagerApi } from "./fixtures";

/**
 * Unités m², m³ et seau, décimales selon l'unité (prompt 50, bloc N, ADR 0150) : « Vendu
 * par » les propose, le pavé du téléphone n'a la virgule que pour ce qui se mesure, 12,5 m²
 * se vendent et 2,5 seaux sont refusés avec un message clair. À 360 px, axe compris.
 */
test.describe.configure({ timeout: 120_000 });

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function noAxeViolation(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((violation) => `${violation.id} ${violation.nodes[0]?.html ?? ""}`),
  ).toEqual([]);
}

async function article(client: ManagerApi, name: string, unit: string, stock: string) {
  const product = (await client.post("/products", {
    name,
    unit,
    unit_price: "1000",
    default_tax_rate: "0",
  })) as { id: string; name: string };
  await client.post("/inventory/movements", {
    product_id: product.id,
    type: "initial",
    qty_delta: stock,
    unit_cost: "600",
  });
  return product;
}

async function addArticle(page: Page, name: string) {
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(name);
  await page.getByRole("button", { name: `Ajouter ${name}` }).click();
  const input = page.getByRole("textbox", { name: `Quantité de ${name}` });
  await expect(input).toBeVisible();
  return input;
}

test("« Vendu par » propose m², m³ et seau, avec le bon pavé", async ({ page }) => {
  await login(page);
  await page.goto("/products/new");
  const soldBy = page.getByRole("button", { name: /^Vendu par/ });
  const stock = page.getByLabel("Quantité en stock");

  await soldBy.click();
  await page.getByRole("option", { name: "Mètre carré (m²)" }).click();
  await expect(stock).toHaveAttribute("inputmode", "decimal");
  await soldBy.click();
  await expect(page.getByRole("option", { name: "Mètre cube (m³)" })).toBeVisible();
  await page.getByRole("option", { name: "Seau" }).click();
  await expect(stock).toHaveAttribute("inputmode", "numeric");
  await noAxeViolation(page);
});

test("12,5 m² se vendent ; 2,5 seaux sont refusés", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const tiles = await article(client, `Carreaux ${marker}`, "m2", "40");
  const paint = await article(client, `Peinture ${marker}`, "seau", "10");
  await login(page);
  await startWithEmptyCart(page, request);

  const tilesQty = await addArticle(page, tiles.name);
  await expect(tilesQty).toHaveAttribute("inputmode", "decimal");
  await tilesQty.fill("12,5");
  await tilesQty.press("Enter");
  await expect(page.getByRole("button", { name: /^Encaisser 12\s500\sF$/ })).toBeVisible();

  const paintQty = await addArticle(page, paint.name);
  await expect(paintQty).toHaveAttribute("inputmode", "numeric");
  await paintQty.fill("2,5");
  await paintQty.press("Enter");
  await expect(
    page.getByText("Cet article se compte par seau : la quantité doit être un nombre entier."),
  ).toBeVisible();
  await noAxeViolation(page);

  await paintQty.fill("3");
  await paintQty.press("Enter");
  await expect(page.getByRole("button", { name: /^Encaisser 15\s500\sF$/ })).toBeVisible();
  await page.getByRole("button", { name: /^Encaisser 15\s500\sF$/ }).click();
  await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible();
});
