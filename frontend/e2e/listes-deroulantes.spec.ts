import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi } from "./fixtures";

/**
 * Listes déroulantes (prompt 51, bloc L, ADR 0151), à 360 px : « Vendu par » et
 * « Catégorie » du nouvel article s'ouvrent en panneau du bas ; « + Nouvelle catégorie » la
 * crée et la choisit sans quitter le formulaire ; les filtres de plus de 4 choix sont des
 * listes qui gardent l'adresse et les anciens liens ; les 4 états du stock restent en puces.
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

test("nouvel article : unité et nouvelle catégorie choisies dans des listes", async ({ page }) => {
  const shelf = `Épices ${crypto.randomUUID().slice(0, 5)}`;
  await login(page);
  await page.goto("/products/new");

  await page.getByRole("button", { name: "Vendu par : Pièce", exact: true }).click();
  const panel = page.getByRole("dialog", { name: "Vendu par" });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("option")).toHaveCount(11);
  await noAxeViolation(page);
  await panel.getByRole("option", { name: "Mètre carré (m²)" }).click();
  await expect(
    page.getByRole("button", { name: "Vendu par : Mètre carré (m²)", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Catégorie : Sans catégorie", exact: true }).click();
  await page.getByRole("button", { name: "+ Nouvelle catégorie" }).click();
  await page.getByLabel("Nom de la catégorie").fill(shelf);
  await page.getByRole("button", { name: "Ajouter la catégorie" }).click();
  await expect(
    page.getByRole("button", { name: `Catégorie : ${shelf}`, exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("Nom de l'article")).toBeVisible();
  await noAxeViolation(page);
});

test("filtres de plus de 4 choix en listes, 4 états du stock en puces", async ({ page }) => {
  await login(page);

  await page.goto("/sales");
  await page.getByRole("button", { name: "État", exact: true }).click();
  await page
    .getByRole("dialog", { name: "État" })
    .getByRole("option", { name: "Annulées" })
    .click();
  await expect(page).toHaveURL(/state=cancelled/);
  await expect(page.getByRole("button", { name: "État : Annulées", exact: true })).toBeVisible();
  await noAxeViolation(page);
  // Ancien lien.
  await page.goto("/sales?state=unpaid");
  await expect(
    page.getByRole("button", { name: "État : Pas encore payées", exact: true }),
  ).toBeVisible();

  await page.goto("/inventory");
  await page.getByRole("button", { name: "Type de mouvement", exact: true }).click();
  await page.getByRole("option", { name: "Perte" }).click();
  await expect(page).toHaveURL(/type=loss/);
  await page
    .getByRole("button", { name: "Retirer le filtre Type de mouvement : Perte", exact: true })
    .click();
  await expect(page).not.toHaveURL(/type=/);

  await page.goto("/finance/debts?status=open");
  await expect(page.getByRole("button", { name: /^Statut : / })).toBeVisible();
  await noAxeViolation(page);

  await page.goto("/products");
  const states = page.getByRole("group", { name: "Filtrer les articles" });
  await expect(states.getByRole("button")).toHaveCount(4);
});
