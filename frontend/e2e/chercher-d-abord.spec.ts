import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi } from "./fixtures";

/**
 * Chercher d'abord (prompt 51, bloc C, ADR 0151), à 360 px : « Encaisser » et « Payer un
 * fournisseur » commencent par une recherche (nom ou téléphone, sans accent), avec les 5
 * plus en retard dessous ; rien n'est choisi d'avance ; « Changer de client » revient à la
 * recherche. « Corriger le stock » : raccourcis, aucun article choisi d'avance.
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
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

test("encaisser : chercher par nom sans accent ou par téléphone, puis choisir", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const digits = `77${String(Date.now()).slice(-7)}`;
  const customer = await client.post("/customers", {
    name: `Aïssatou Bâ ${marker}`,
    phone: digits,
  });
  await client.post("/debts", {
    party_type: "customer",
    customer_id: customer.id,
    principal: "7000",
  });
  await login(page);
  await page.goto("/finance/collect");

  const search = page.getByRole("searchbox", { name: "Chercher un client" });
  await expect(search).toBeVisible();
  const shortcuts = page.getByRole("list", { name: "Les plus en retard" });
  await expect(shortcuts.getByRole("button")).not.toHaveCount(0);
  expect(await shortcuts.getByRole("button").count()).toBeLessThanOrEqual(5);
  // Rien n'est choisi d'avance.
  await expect(page.getByRole("button", { name: /^Encaisser/ })).toHaveCount(0);
  await noAxeViolation(page);

  await search.fill(`aissatou ba ${marker}`);
  const results = page.getByRole("list", { name: "Clients trouvés" });
  // La recherche est approchée (trigrammes) : le nom exact vient en tête.
  await expect(results.getByRole("button").first()).toContainText(customer.name);
  await search.fill(digits.slice(-6));
  await expect(results.getByRole("button", { name: new RegExp(marker) })).toBeVisible();
  await results.getByRole("button", { name: new RegExp(marker) }).click();
  await expect(page).toHaveURL(new RegExp(`customer=${customer.id}`));
  await expect(page.getByRole("heading", { name: customer.name })).toBeVisible();
  await noAxeViolation(page);

  await page.getByRole("button", { name: "Changer de client" }).click();
  await expect(page.getByRole("searchbox", { name: "Chercher un client" })).toBeVisible();

  await page.getByRole("searchbox", { name: "Chercher un client" }).fill(`zz${marker}`);
  await expect(page.getByText("Personne ne vous doit sous ce nom")).toBeVisible();
});

test("payer un fournisseur : même recherche, le lien choisit directement", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = await client.post("/suppliers", { name: `Grossiste Médina ${marker}` });
  await client.post("/debts", {
    party_type: "supplier",
    supplier_id: supplier.id,
    principal: "40000",
  });
  await login(page);
  await page.goto("/finance/pay");
  const search = page.getByRole("searchbox", { name: "Chercher un fournisseur" });
  await search.fill(`medina ${marker}`);
  await expect(
    page.getByRole("list", { name: "Fournisseurs trouvés" }).getByRole("button").first(),
  ).toContainText(supplier.name);

  await page.goto(`/finance/pay?supplier=${supplier.id}`);
  await expect(page.getByRole("heading", { name: supplier.name })).toBeVisible();
});

test("corriger le stock : raccourcis, aucun article choisi d'avance", async ({ page }) => {
  await login(page);
  await page.goto("/inventory/adjust");
  await expect(page.getByRole("searchbox", { name: "Chercher un article" })).toBeVisible();
  await expect(page.getByText("Choisissez un article à gauche.")).toBeVisible();
  const picks = page.getByRole("radiogroup").first().getByRole("radio");
  expect(await picks.count()).toBeLessThanOrEqual(5);
  for (const radio of await picks.all()) await expect(radio).not.toBeChecked();
  await noAxeViolation(page);
});
