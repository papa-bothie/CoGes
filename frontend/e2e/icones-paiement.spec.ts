import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Icônes des moyens de paiement (prompt 47, bloc I ; ADR 0145), sur un téléphone de
 * 360 px : les puces de la caisse et le partage montrent l'image du moyen avec son nom,
 * la vente payée par Wave l'affiche dans « Dernières ventes », sur sa fiche et dans le
 * journal de caisse. Chaque image se charge depuis `/payment/` ; axe sans violation.
 */
test.describe.configure({ timeout: 120_000 });
test.use({ viewport: { width: 360, height: 780 } });

async function login(page: Page) {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function checkPage(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(audit.violations).toEqual([]);
}

/** Toutes les images de moyen visibles sont chargées (aucun fichier manquant). */
async function imagesLoaded(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(() =>
        [...document.querySelectorAll<HTMLImageElement>("[data-method-icon] img")].every(
          (image) => image.complete && image.naturalWidth > 0,
        ),
      ),
    )
    .toBe(true);
}

test("une vente payée par Wave montre l'icône partout, nom compris", async ({ page, request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "10" });
  await login(page);
  await page.goto("/sales/new");
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(product.name);
  await page.getByRole("button", { name: `Ajouter ${product.name}` }).click();
  await page.waitForLoadState("networkidle");

  // Les puces : image décorative, le nom reste le nom accessible.
  const wave = page.getByRole("button", { name: "Wave", exact: true });
  await expect(wave.locator("[data-method-icon='wave'] img")).toHaveAttribute(
    "src",
    /\/payment\/wave\.png/,
  );
  await expect(page.locator("[data-method-icon='cash'] img").first()).toBeVisible();
  await imagesLoaded(page);
  await checkPage(page);

  // Le partage : l'image suit le moyen choisi.
  await page.getByRole("button", { name: "Payer avec plusieurs moyens" }).click();
  await expect(page.locator("fieldset [data-method-icon='cash']")).toBeVisible();
  await page.getByRole("button", { name: "Ajouter un moyen" }).click();
  await page.getByLabel("Moyen 2").selectOption("orange_money");
  await expect(page.locator("fieldset [data-method-icon='orange_money']")).toBeVisible();
  await imagesLoaded(page);
  await checkPage(page);
  await page.getByRole("button", { name: "Un seul moyen" }).click();

  await wave.click();
  await page.getByRole("button", { name: /^Encaisser / }).click();
  await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible();
  const receipt = await page.getByRole("link", { name: "Imprimer le reçu" }).getAttribute("href");
  const saleId = receipt!.split("/")[2] ?? "";

  // « Dernières ventes » : l'icône seule, le nom en infobulle et pour le lecteur d'écran.
  await page.goto("/sales/new");
  const row = page.locator(`a[href="/sales/${saleId}"]`);
  await expect(row.first().locator("[title='Wave'] [data-method-icon='wave']")).toBeVisible();
  await expect(row.first().getByText("Wave", { exact: true })).toHaveClass(/sr-only/);
  await imagesLoaded(page);
  await checkPage(page);

  // Fiche de la vente.
  await page.goto(`/sales/${saleId}`);
  await expect(page.locator("[data-method-icon='wave']").first()).toBeVisible();
  await imagesLoaded(page);
  await checkPage(page);

  // Journal de caisse : par moyen et ligne par ligne.
  await page.goto("/finance/cash");
  await expect(page.locator("[data-method-icon='wave']").first()).toBeVisible();
  await imagesLoaded(page);
  await checkPage(page);
});
