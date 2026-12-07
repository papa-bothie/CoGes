import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, managerToken, stockedProduct } from "./fixtures";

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
  await expect(page.getByText("À livrer", { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Quartier" }).fill("Médina");
  await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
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

test.describe("sur un ordinateur", () => {
  test.use({ viewport: { width: 1280, height: 900 }, hasTouch: false });

  test("remise globale répartie au même total, « Imprimer » le devis et le bon", async ({
    page,
    request,
  }) => {
    // Le lecteur PDF du cadre caché : on compte l'impression qu'il reçoit, sans boîte réelle.
    await page.addInitScript(() => {
      const scope = window as unknown as { __cogesPrints: number };
      scope.__cogesPrints = 0;
      const original = Object.getOwnPropertyDescriptor(
        HTMLIFrameElement.prototype,
        "contentWindow",
      )!;
      Object.defineProperty(HTMLIFrameElement.prototype, "contentWindow", {
        configurable: true,
        get(this: HTMLIFrameElement) {
          const view = original.get!.call(this) as Window | null;
          if (view && this.id === "coges-print-frame") {
            view.print = () => {
              scope.__cogesPrints += 1;
            };
          }
          return view;
        },
      });
    });
    // Chromium sans interface n'a pas de lecteur PDF : un PDF dans un cadre y devient un
    // téléchargement et le cadre ne se charge jamais. Le cadre reçoit donc un texte, et le vrai
    // PDF de chaque pièce est relu à part par l'API (`pdfOf`).
    const served: string[] = [];
    await page.route(/\/api\/v1\/(quotes|delivery-notes)\/[^/]+\/pdf$/, async (route) => {
      served.push(new URL(route.request().url()).pathname);
      await route.fulfill({ status: 200, body: "PDF", contentType: "text/plain" });
    });
    const refused: string[] = [];
    page.on("console", (message) => {
      if (/Content Security Policy|Refused to frame/i.test(message.text()))
        refused.push(message.text());
    });
    const prints = () =>
      page.evaluate(() => (window as unknown as { __cogesPrints: number }).__cogesPrints);
    const printFrame = page.locator("iframe#coges-print-frame");

    const client = await managerApi(request);
    const token = await managerToken(request, E2E);
    const pdfOf = async (path: string) => {
      const response = await request.get(path, { headers: { Authorization: `Bearer ${token}` } });
      expect(response.headers()["content-type"]).toBe("application/pdf");
      return (await response.body()).subarray(0, 5).toString("latin1");
    };
    const first = await stockedProduct(client, { stock: "10", price: "1000" });
    const second = await stockedProduct(client, { stock: "10", price: "1000" });
    const third = await stockedProduct(client, { stock: "10", price: "1000" });

    await page.goto("/login");
    await loginThroughUi(page, E2E);
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

    // 1. Trois articles à 1 000 F, remise globale de 100 F : 33 + 33 + 34 sur la vente.
    await page.goto("/sales/quotes/new");
    await page.getByRole("textbox", { name: "Nom du client" }).fill("Atelier Diop");
    for (const product of [first, second, third]) {
      await page.getByRole("searchbox", { name: "Ajouter un article" }).fill(product.name);
      await page.getByRole("button", { name: new RegExp(product.name) }).click();
    }
    await expect(page.getByRole("radio", { name: "F", exact: true })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await page
      .getByRole("textbox", { name: "Montant ou pourcentage de la remise globale" })
      .fill("100");
    await page.getByRole("button", { name: "Enregistrer le devis" }).click();
    await expect(page.getByRole("heading", { name: /Devis n° \d+/ })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText("Remise globale", { exact: true })).toBeVisible();
    await expect(page.getByText(/^2\s900\sF$/)).toBeVisible();
    await axe(page);

    // 2. « Imprimer », à côté de « Télécharger » : le PDF dans un cadre, puis l'impression.
    const download = page.getByRole("button", { name: "Télécharger le PDF" });
    const print = page.getByRole("button", { name: "Imprimer" });
    await expect(download.locator("xpath=following-sibling::*[1]")).toHaveText("Imprimer");
    await print.click();
    await expect.poll(prints).toBe(1);
    expect(served).toHaveLength(1);
    expect(await pdfOf(served[0]!)).toBe("%PDF-");
    await expect(printFrame).toHaveAttribute("src", /^blob:/);
    expect(refused).toEqual([]);

    // 3. En pourcentage : 10 % de 3 000 = 300.
    await page.getByRole("link", { name: "Modifier" }).click();
    await page.getByRole("radio", { name: "%" }).click();
    await page
      .getByRole("textbox", { name: "Montant ou pourcentage de la remise globale" })
      .fill("10");
    await page.getByRole("button", { name: "Enregistrer le devis" }).click();
    await expect(page.getByText("Remise globale (10 %)")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText(/^2\s700\sF$/)).toBeVisible();

    // 4. Transformer en vente : pas de remise globale, le même total.
    await page.getByRole("button", { name: "Accepté par le client" }).click();
    await page.getByRole("button", { name: "Transformer en vente" }).click();
    await expect(page).toHaveURL(/\/sales\/[0-9a-f-]+\/edit$/, { timeout: 30_000 });
    const saleUrl = page.url().replace(/\/edit$/, "");
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: /^Encaisser 2\s700\sF$/ }).click();
    await expect(page.getByRole("heading", { name: "Vente enregistrée" })).toBeVisible({
      timeout: 30_000,
    });

    // 5. Le bon : « Point de repère » et son exemple, puis « Imprimer ».
    await page.goto(saleUrl);
    await page.getByRole("button", { name: "Bon de livraison" }).click();
    await expect(page.getByRole("heading", { name: /Bon de livraison n° \d+/ })).toBeVisible({
      timeout: 30_000,
    });
    await expect(
      page.getByRole("textbox", { name: "Point de repère (facultatif)" }),
    ).toHaveAttribute("placeholder", "Ex. : en face de la mosquée, à côté de la pharmacie");
    await page.getByRole("button", { name: "Imprimer" }).click();
    // Le compteur repart de zéro à chaque page chargée.
    await expect.poll(prints).toBe(1);
    expect(served).toHaveLength(2);
    expect(served[1]).toMatch(/^\/api\/v1\/delivery-notes\//);
    expect(await pdfOf(served[1]!)).toBe("%PDF-");
    await expect(printFrame).toHaveCount(1);
    expect(refused).toEqual([]);
    await axe(page);
  });
});
