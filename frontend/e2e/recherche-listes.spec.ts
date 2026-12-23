import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi } from "./fixtures";

/**
 * Une recherche dans chaque longue liste (prompt 50, bloc R, ADR 0150) : au-delà de 10
 * fournisseurs ou de 10 catégories, le choix se fait par une recherche sans accent, au
 * clavier comme au doigt. À 360 px, axe compris.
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

test("livraison : chercher le fournisseur sans accent, au clavier", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 5);
  for (let index = 1; index <= 11; index += 1) {
    await client.post("/suppliers", { name: `Grossiste ${marker} ${index}` });
  }
  await client.post("/suppliers", { name: `Société Générale ${marker}` });

  await login(page);
  await page.goto("/inventory/receive");
  const field = page.getByRole("combobox", { name: "Chercher un fournisseur" });
  await field.fill(`societe generale ${marker}`);
  const list = page.getByRole("listbox", { name: "Chercher un fournisseur" });
  // La plus proche en tête (la recherche est approchée ; « Chargement… » est une option
  // inactive : on attend le vrai résultat).
  await expect(list.getByRole("option").first()).toHaveText(`Société Générale ${marker}`);
  await field.press("Enter");
  await expect(
    page.getByRole("group", { name: "Qui livre ?" }).getByRole("button", {
      name: `Société Générale ${marker}`,
    }),
  ).toHaveAttribute("aria-pressed", "true");

  await field.fill("qxwzjvk");
  await expect(list.getByText("Aucun résultat.")).toBeVisible();
  await noAxeViolation(page);
});

test("nouvel article : chercher la catégorie parmi plus de 10", async ({ page, request }) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 5);
  for (let index = 1; index <= 11; index += 1) {
    await client.post("/categories", { name: `Rayon ${marker} ${index}` });
  }
  await client.post("/categories", { name: `Épices ${marker}` });

  await login(page);
  await page.goto("/products/new");
  await page.getByRole("button", { name: "Catégorie : Sans catégorie" }).click();
  const field = page.getByRole("combobox", { name: "Chercher une catégorie" });
  await field.fill(`EPICES ${marker}`);
  await page.getByRole("option", { name: `Épices ${marker}` }).click();
  await expect(page.getByRole("button", { name: `Catégorie : Épices ${marker}` })).toBeVisible();
  await noAxeViolation(page);
});
