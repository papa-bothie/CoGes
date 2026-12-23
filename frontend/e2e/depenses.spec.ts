import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, pickExpenseType } from "./fixtures";

/**
 * Enregistrer une dépense (prompt 51, bloc D, ADR 0151), à 360 px : type, montant, moyen,
 * note ; le bouton dit le montant ; après l'envoi, montant et note vidés, type et moyen
 * gardés ; la note paraît dans « Dernières dépenses ». « Gérer les types de dépenses » :
 * un type sans dépense se retire puis revient par « Annuler ».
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

test("une dépense avec sa note, puis la suivante sans retaper le type", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const category = await client.post("/expense-categories", {
    name: `Courant ${marker}`,
    kind: "variable",
  });
  await login(page);
  await page.goto("/finance/expenses");

  await pickExpenseType(page, category.name);
  await expect(page.getByText("Tapez le montant.")).toBeVisible();
  // À 360 px, pas de pavé : le champ ouvre le clavier numérique du téléphone.
  await expect(page.getByRole("group", { name: "Pavé numérique" })).toBeHidden();
  const amount = page.getByRole("textbox", { name: "Combien ?" });
  await expect(amount).toHaveAttribute("inputmode", "numeric");
  await amount.fill("15000");
  await page.getByRole("button", { name: "Wave", exact: true }).click();
  const note = page.getByRole("textbox", { name: "Note (facultatif)" });
  await note.fill(`Facture novembre ${marker}`);
  await noAxeViolation(page);

  await page.getByRole("button", { name: /^Enregistrer 15\s000\sF$/ }).click();
  await expect(
    page.getByText(new RegExp(`^Dépense de 15\\s000\\sF enregistrée \\(${category.name}\\)$`)),
  ).toBeVisible();
  await expect(note).toHaveValue("");
  await expect(page.getByRole("textbox", { name: "Combien ?" })).toHaveValue("");
  await expect(page.getByRole("button", { name: "Wave", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByRole("button", { name: "Enregistrer la dépense" })).toBeDisabled();
  await expect(page.getByText(`Facture novembre ${marker}`)).toBeVisible();

  // Les dernières dépenses et « Toutes les dépenses » montrent la note.
  await page.goto("/finance/expenses/all");
  await expect(page.getByText(`Facture novembre ${marker}`)).toBeVisible();
});

test("un type sans dépense se retire, « Annuler » le remet", async ({ page, request }) => {
  const client = await managerApi(request);
  const category = await client.post("/expense-categories", {
    name: `Gaz ${crypto.randomUUID().slice(0, 6)}`,
    kind: "variable",
  });
  await login(page);
  await page.goto("/finance/expenses");
  await page.getByRole("button", { name: "Gérer les types de dépenses" }).click();
  const dialog = page.getByRole("dialog", { name: "Types de dépense" });
  await dialog.getByRole("button", { name: `Modifier ${category.name}` }).click();
  await noAxeViolation(page);
  await dialog.getByRole("button", { name: "Retirer", exact: true }).click();
  await expect(dialog.getByRole("status")).toHaveText(new RegExp(`${category.name} retiré`));
  await expect(dialog.getByText(category.name, { exact: true })).toHaveCount(0);
  await noAxeViolation(page);
  await dialog.getByRole("button", { name: "Annuler", exact: true }).click();
  await expect(dialog.getByText(category.name, { exact: true })).toBeVisible();
});
