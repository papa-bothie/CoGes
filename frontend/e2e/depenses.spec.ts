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

/**
 * Les types créés par un parcours sont rangés après lui : retirés s'ils n'ont aucune
 * dépense, cachés sinon. La base e2e ne s'encombre plus de « Courant 8e9a89 ».
 */
const createdTypes = new Set<string>();

test.afterEach(async ({ request }) => {
  if (createdTypes.size === 0) return;
  const client = await managerApi(request);
  for (let page = 1; createdTypes.size > 0; page += 1) {
    const { items } = (await client.get(`/expense-categories?page=${page}&page_size=100`)) as {
      items: { id: string; name: string; has_expenses: boolean; hidden: boolean }[];
    };
    for (const type of items.filter((item) => createdTypes.has(item.name))) {
      if (type.has_expenses) {
        if (!type.hidden) await client.patch(`/expense-categories/${type.id}`, { hidden: true });
      } else {
        await client.delete(`/expense-categories/${type.id}`);
      }
      createdTypes.delete(type.name);
    }
    if (items.length < 100) break;
  }
  createdTypes.clear();
});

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
  createdTypes.add(category.name);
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
  createdTypes.add(category.name);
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

for (const [width, height] of [
  [360, 780],
  [1280, 900],
] as const) {
  test(`« Gérer les types » à ${width} px : ajout en haut, déjà choisi, icône au crayon`, async ({
    page,
    request,
  }) => {
    await managerApi(request);
    const name = `Frais bancaires ${crypto.randomUUID().slice(0, 6)}`;
    createdTypes.add(name);
    await page.setViewportSize({ width, height });
    await page.goto("/login");
    await loginThroughUi(page, E2E);
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await page.goto("/finance/expenses");
    await page.getByRole("button", { name: "Gérer les types de dépenses" }).click();
    const dialog = page.getByRole("dialog", { name: "Types de dépense" });
    const box = (await dialog.boundingBox())!;
    if (width < 640) {
      // Plein écran sur téléphone.
      expect(Math.round(box.width)).toBe(width);
      expect(Math.round(box.height)).toBe(height);
    } else {
      expect(box.width).toBeLessThanOrEqual(480);
    }
    // Plus de zone qui défile dans le panneau : la liste suit sa hauteur.
    const list = dialog.getByRole("list", { name: "Types de dépense" });
    await expect(list).toHaveCSS("overflow-y", "visible");

    // L'ajout est en haut : le champ vient avant la liste.
    const field = dialog.getByRole("textbox", { name: "Nouveau type" });
    expect((await field.boundingBox())!.y).toBeLessThan((await list.boundingBox())!.y);
    expect((await field.boundingBox())!.height).toBeGreaterThanOrEqual(48);
    await field.fill(name);
    await expect(dialog.getByRole("button", { name: "Banque" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await dialog.getByRole("radio", { name: "Variable" }).click();
    await noAxeViolation(page);
    await dialog.getByRole("button", { name: "Ajouter", exact: true }).click();
    await expect(dialog.getByRole("status")).toHaveText("Type de dépense ajouté.");
    await expect(list.getByText(name, { exact: true })).toBeVisible();

    // Au crayon : changer l'icône.
    await dialog.getByRole("button", { name: `Modifier ${name}` }).click();
    const row = list.getByRole("listitem").filter({ hasText: name });
    await row.getByRole("button", { name: "Nettoyage" }).click();
    await row.getByRole("button", { name: "Enregistrer", exact: true }).click();
    await expect(dialog.getByRole("status")).toHaveText("Type de dépense modifié.");
    await noAxeViolation(page);

    // Les cibles du panneau gardent 48 px.
    for (const target of await dialog.getByRole("button").all()) {
      if (!(await target.isVisible())) continue;
      const size = (await target.boundingBox())!;
      expect(Math.min(size.width, size.height), await target.innerText()).toBeGreaterThanOrEqual(
        48,
      );
    }

    // Fermé, le type ajouté est déjà choisi dans le formulaire.
    await page.keyboard.press("Escape");
    await expect(page.getByText("Tapez le montant.")).toBeVisible();
    const chosen = page
      .getByRole("radio", { name, exact: true })
      .or(page.getByRole("button", { name: `Autre type : ${name}` }));
    await expect(chosen.first()).toBeVisible();
  });
}
