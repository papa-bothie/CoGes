import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Devis et bon de livraison (prompt 45, ADR 0136), de bout en bout sur un téléphone :
 * devis → envoi → transformation → vente (au-delà du stock : baisser la quantité) →
 * bon de livraison → livré. L'entreprise de parcours est au palier « sur devis », qui
 * porte les droits de Business (devis compris).
 */
test.describe.configure({ timeout: 180_000, mode: "serial" });
test.use({ viewport: { width: 360, height: 760 } });

async function noHorizontalScroll(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
}

async function axe(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(result.violations).toEqual([]);
}

test("devis → envoi → vente → bon de livraison → livré", async ({ page, request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "5", price: "1000" });
  // WhatsApp s'ouvre dans un nouvel onglet quand le téléphone ne partage pas de fichier.
  page.on("popup", (popup) => void popup.close());

  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  // 1. Le devis : un client sans fiche, 8 articles alors qu'il n'en reste que 5.
  await page.goto("/sales/quotes");
  await expect(page.getByRole("navigation", { name: "Rubrique Vendre" })).toBeVisible();
  await page.getByRole("link", { name: "Nouveau devis" }).click();
  await page.getByRole("textbox", { name: "Nom du client" }).fill("Chantier Ndiaye");
  await page.getByRole("searchbox", { name: "Ajouter un article" }).fill(product.name);
  await page.getByRole("button", { name: new RegExp(product.name) }).click();
  await page.getByRole("textbox", { name: "Quantité" }).fill("8");
  await noHorizontalScroll(page);
  await page.getByRole("button", { name: "Enregistrer le devis" }).click();
  await expect(page.getByRole("heading", { name: /Devis n° \d+/ })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("Brouillon")).toBeVisible();
  await axe(page);

  // 2. Envoyer : le PDF part (téléchargé ici) et le devis passe « Envoyé ».
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Envoyer sur WhatsApp" }).click();
  expect((await download).suggestedFilename()).toMatch(/^Devis-\d{4}-.+\.pdf$/);
  await expect(page.getByText("Envoyé", { exact: true })).toBeVisible();
  const quoteUrl = page.url();

  // 3. Transformer : la vente s'ouvre préremplie, la ligne dit le stock qui manque.
  await page.getByRole("button", { name: "Transformer en vente" }).click();
  await expect(page).toHaveURL(/\/sales\/[0-9a-f-]+\/edit$/, { timeout: 30_000 });
  await expect(page.getByRole("link", { name: /Vente du devis n° \d+/ })).toBeVisible();
  await expect(page.getByText("Stock insuffisant : 5 disponibles sur 8")).toBeVisible();
  await page.getByRole("button", { name: "Baisser à 5" }).click();
  await expect(page.getByText("Stock insuffisant")).toHaveCount(0);
  await page.waitForLoadState("networkidle");
  await page.getByRole("button", { name: /^Encaisser 5\s000\sF$/ }).click();
  await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible({
    timeout: 30_000,
  });

  // 4. Le devis est transformé, et mène à sa vente.
  await page.goto(quoteUrl);
  await expect(page.getByText("Transformé en vente")).toBeVisible();
  await page.getByRole("link", { name: /→ Vente n° \d+/ }).click();
  await expect(page).toHaveURL(/\/sales\/[0-9a-f-]+$/);

  // 5. Le bon de livraison, une adresse, puis « Livré » avec le récepteur.
  await page.getByRole("button", { name: "Bon de livraison" }).click();
  await expect(page.getByRole("heading", { name: /Bon de livraison n° \d+/ })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("À livrer")).toBeVisible();
  await page.getByRole("textbox", { name: "Quartier" }).fill("Médina");
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await noHorizontalScroll(page);
  await axe(page);
  await page.getByRole("button", { name: "Partie en livraison" }).click();
  await expect(page.getByText("En cours de livraison")).toBeVisible();
  await page.getByRole("button", { name: "Livré", exact: true }).click();
  await page.getByRole("textbox", { name: "Reçu par" }).fill("Chef de chantier");
  await page.getByRole("button", { name: "Confirmer la livraison" }).click();
  await expect(page.getByText("Livré", { exact: true })).toBeVisible();

  // 6. Le suivi du devis va jusqu'au bon : DEV → Vente → BL.
  await page.goto(quoteUrl);
  await expect(page.getByRole("link", { name: /→ Bon de livraison n° \d+/ })).toBeVisible();
});

test("depuis le tableau de bord, Devis et Livraisons s'atteignent sans taper d'adresse", async ({
  page,
}) => {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  // « Vendre » ouvre la caisse ; la rangée de la rubrique y mène aux devis et aux livraisons.
  await page
    .getByRole("navigation", { name: "Menu principal" })
    .getByRole("link", { name: "Vendre", exact: true })
    .click();
  await expect(page).toHaveURL(/\/sales\/new$/);
  const rubrique = page.getByRole("navigation", { name: "Rubrique Vendre" });
  await rubrique.getByRole("link", { name: "Devis" }).click();
  await expect(page).toHaveURL(/\/sales\/quotes$/);
  await expect(rubrique.getByRole("link", { name: "Devis" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await rubrique.getByRole("link", { name: "Livraisons" }).click();
  await expect(page).toHaveURL(/\/sales\/deliveries$/);
  await expect(rubrique.getByRole("link", { name: "Livraisons" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  // La rangée à 360 px, sans débordement, et sans défaut d'accessibilité (sur cet écran :
  // la liste des ventes a ses propres contrôles).
  await page.setViewportSize({ width: 360, height: 780 });
  await noHorizontalScroll(page);
  await axe(page);
  // Et la liste des ventes y ramène, avec la même rangée.
  await rubrique.getByRole("link", { name: "Ventes", exact: true }).click();
  await expect(page).toHaveURL(/\/sales$/);
  await expect(rubrique.getByRole("link", { name: "Devis" })).toBeVisible();
});
