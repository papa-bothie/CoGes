import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Changer le prix d'achat prend effet tout de suite (prompt 57, ADR 0156), sur un téléphone :
 * la fenêtre annonce l'effet, la fiche et le journal montrent le nouveau coût aussitôt.
 */
test.describe.configure({ timeout: 120_000 });

async function openSheet(page: Page, productId: string, scheme: "light" | "dark") {
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto(`/products/${productId}`);
  await expect(page.getByText(/^Acheté 600/)).toBeVisible();
  await page.getByRole("button", { name: "Changer les prix" }).click();
}

async function clean(page: Page) {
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
}

for (const scheme of ["light", "dark"] as const) {
  test(`le stock est recompté au nouveau prix d'achat (${scheme})`, async ({ page, request }) => {
    const client = await managerApi(request);
    const product = await stockedProduct(client, { stock: "38" });
    await openSheet(page, product.id, scheme);
    await clean(page);

    await page.getByLabel("Prix d'achat (F)").fill("700");
    await page.getByRole("button", { name: "Enregistrer" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(/sera compté à 700\sF au lieu de 600\sF\./);
    await expect(dialog).toContainText(/Valeur du stock : 22\s800\sF → 26\s600\sF\./);
    await expect(dialog).toContainText("Les ventes déjà faites ne changent pas.");
    await dialog.getByRole("button", { name: "Erreur de saisie" }).click();
    await clean(page);
    await page.screenshot({
      path: `../docs/design/captures/prompt-57/${scheme}/changer-prix-achat.png`,
      animations: "disabled",
    });

    // « Annuler » n'écrit rien.
    await dialog.getByRole("button", { name: "Annuler" }).click();
    await expect(dialog).toHaveCount(0);
    const [untouched] = (await client.get(`/inventory/stock?product_id=${product.id}`)).items;
    expect(untouched.avg_cost).toMatch(/^600/);

    await page.getByRole("button", { name: "Enregistrer" }).click();
    await dialog.getByRole("button", { name: "Confirmer" }).click();
    await expect(
      page.getByText(/Prix d'achat changé\. Le stock est maintenant compté à 700\sF\./),
    ).toBeVisible();
    await expect(page.getByText(/^Acheté 700/)).toBeVisible();
    await expect(page.getByText(/^Prix d'achat changé : 600\sF → 700\sF$/)).toBeVisible();

    const [line] = (await client.get(`/inventory/stock?product_id=${product.id}`)).items;
    expect(Number(line.stock_value)).toBe(26600);

    // Le journal le raconte aussi, avec le motif, sans quantité ni « Corriger ».
    await page.goto(`/inventory?tab=journal&product=${product.id}`);
    const row = page.getByRole("listitem").filter({ hasText: "Prix d'achat changé" });
    await expect(row).toContainText(/600\sF → 700\sF/);
    await expect(row).toContainText("Erreur de saisie");
    await expect(row.getByRole("button", { name: "Corriger" })).toHaveCount(0);
  });
}
