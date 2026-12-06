import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  E2E,
  createAccount,
  loginThroughUi,
  managerApi,
  stockedProduct,
  type Credentials,
} from "./fixtures";

/**
 * Le prix d'achat et le gain par article : gérant seulement (prompt 46, bloc G, ADR 0137).
 * L'article coûte 600 F et se vend 1 000 F : la fiche du gérant montre « Acheté 600 F » et
 * « Gagné par pièce 400 F » ; celles du vendeur et du comptable n'en montrent rien.
 */
test.describe.configure({ timeout: 120_000 });

async function openSheet(page: Page, who: Credentials, productId: string) {
  await page.goto("/login");
  await loginThroughUi(page, who);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto(`/products/${productId}`);
  await expect(page.getByText("Prix de vente", { exact: true })).toBeVisible();
}

test("le gérant voit ce qu'il a payé et ce qu'il gagne", async ({ page, request }) => {
  const product = await stockedProduct(await managerApi(request), { stock: "5" });
  await openSheet(page, E2E, product.id);
  await expect(page.getByText(/^Gagné par pièce$/)).toBeVisible();
  await expect(page.getByText(/^Acheté 600/)).toBeVisible();

  await page.getByRole("button", { name: "Changer les prix" }).click();
  await expect(page.getByText("Prix d'achat (F)", { exact: true })).toBeVisible();
});

for (const role of ["vendeur", "comptable"] as const) {
  test(`le ${role} ne voit ni le prix d'achat ni le gain`, async ({ page, request }) => {
    const product = await stockedProduct(await managerApi(request), { stock: "5" });
    const account = await createAccount(request, role);
    await openSheet(page, account, product.id);
    await expect(page.getByText(/Gagné par/)).toHaveCount(0);
    await expect(page.getByText(/Acheté/)).toHaveCount(0);
    await expect(page.getByText(/600/)).toHaveCount(0);
  });
}

test("« Changer les prix » sans le droit : le prix de vente seul", async ({ page, request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "5" });
  await client.post(`/products/${product.id}/prices`, { unit_price: "1000", cost_price: "600" });
  // Un rôle sur mesure qui change les prix sans voir les coûts.
  const role = await client.post("/roles", {
    name: `Prix ${crypto.randomUUID().slice(0, 6)}`,
    permissions: ["products:read", "inventory:read", "prices:read", "prices:create"],
  });
  const email = `prix-e2e-${Date.now()}@${E2E.slug}.example.com`;
  const password = "prix-e2e-2026";
  await client.post("/users", {
    email,
    full_name: "Prix E2E",
    password,
    role_ids: [role.id],
  });
  await openSheet(page, { slug: E2E.slug, email, password }, product.id);
  await page.getByRole("button", { name: "Changer les prix" }).click();
  await expect(page.getByText("Prix d'achat (F)", { exact: true })).toHaveCount(0);
  const sale = page.getByRole("textbox").first();
  await sale.fill("1200");
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await expect(page.getByText("Prix enregistrés.")).toBeVisible();

  // Le prix d'achat est resté celui du gérant.
  const seen = await client.get(`/products/${product.id}`);
  expect(seen.unit_price).toMatch(/^1200/);
  expect(seen.cost_price).toMatch(/^600/);
});

/**
 * Prix d'achat facultatif (prompt 46, bloc P, ADR 0138) : une personne qui ajoute des
 * articles l'enregistre sans prix d'achat ; le gérant le retrouve dans « À compléter » et
 * le renseigne, la fiche montre alors ce qu'il a payé.
 */
test("un article créé sans prix d'achat, complété par le gérant", async ({ page, request }) => {
  const client = await managerApi(request);
  const role = await client.post("/roles", {
    name: `Rayon ${crypto.randomUUID().slice(0, 6)}`,
    permissions: [
      "products:read",
      "products:create",
      "categories:read",
      "inventory:read",
      "inventory:create",
    ],
  });
  const email = `sans-prix-${Date.now()}@${E2E.slug}.example.com`;
  const password = "sans-prix-2026";
  await client.post("/users", { email, full_name: "Sans Prix", password, role_ids: [role.id] });
  const name = `Savon sans prix ${crypto.randomUUID().slice(0, 6)}`;

  await page.goto("/login");
  await loginThroughUi(page, { slug: E2E.slug, email, password });
  await expect(page).toHaveURL(/\/(dashboard|products)/, { timeout: 30_000 });
  await page.goto("/products/new");
  await page.getByLabel("Nom de l'article").fill(name);
  await page.getByLabel("Prix de vente (F)").fill("500");
  await expect(
    page.getByText("Laissez vide si vous ne le connaissez pas", { exact: false }),
  ).toBeVisible();
  const stock = page.getByLabel("Quantité en stock");
  await stock.fill("6");
  await page.getByRole("button", { name: "Enregistrer l'article" }).click();
  await expect(page.getByText(name).first()).toBeVisible();
  await page.context().clearCookies();

  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto("/inventory/a-completer");
  const row = page.getByRole("listitem").filter({ hasText: name });
  await row.getByRole("button", { name: "Renseigner le prix d'achat" }).click();
  await row.getByLabel("Prix d'achat (F)").fill("350");
  await row.getByRole("button", { name: "Enregistrer le prix d'achat" }).click();
  await expect(
    page.getByText(`Prix d'achat de ${name} enregistré`, { exact: false }),
  ).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: name })).toHaveCount(0);

  const products = await client.get(`/products?search=${encodeURIComponent(name)}`);
  const id = products.items[0].id as string;
  await page.goto(`/products/${id}`);
  await expect(page.getByText(/^Acheté 350/)).toBeVisible();
});

for (const scheme of ["light", "dark"] as const) {
  test(`« À compléter » sans violation axe à 360 px (${scheme})`, async ({ page, request }) => {
    const client = await managerApi(request);
    await client.post("/inventory/products", {
      name: `Sans prix axe ${crypto.randomUUID().slice(0, 6)}`,
      unit_price: "700",
      opening_qty: "3",
    });
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 780 });
    await page.goto("/login");
    await loginThroughUi(page, E2E);
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await page.goto("/inventory/a-completer");
    await expect(page.getByRole("heading", { level: 1, name: "À compléter" })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Renseigner le prix d'achat" }).first(),
    ).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      results.violations.filter((v) => ["serious", "critical"].includes(v.impact ?? "")),
    ).toEqual([]);
  });
}
