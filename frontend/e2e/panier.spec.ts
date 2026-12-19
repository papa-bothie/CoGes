import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  E2E,
  emptyMyDrafts,
  loginThroughUi,
  managerApi,
  startWithEmptyCart,
  stockedProduct,
} from "./fixtures";

/**
 * Panier : croix, corbeille, « Annuler », barre du téléphone (prompt 50, bloc P, ADR 0150).
 * À 360 px : une ligne de 5 retirée puis remise ; le panier vidé puis remis (prix changé et
 * son motif, remise, même ordre) ; la barre ne cache jamais « Encaisser ».
 */
test.describe.configure({ timeout: 150_000 });

// Le panier laissé rempli serait repris par la vente suivante (ADR 0070) : il est rendu vide.
test.afterEach(async ({ request }) => {
  await emptyMyDrafts(request);
});

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function add(page: Page, name: string) {
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(name);
  await page.getByRole("button", { name: `Ajouter ${name}` }).click();
  await expect(page.getByRole("textbox", { name: `Quantité de ${name}` })).toBeVisible();
}

/** Les noms des lignes du panier, dans l'ordre. */
async function cartOrder(page: Page, names: string[]) {
  const positions = await Promise.all(
    names.map(async (name) => {
      const box = await page.getByRole("textbox", { name: `Quantité de ${name}` }).boundingBox();
      return { name, top: box?.y ?? -1 };
    }),
  );
  return positions.sort((a, b) => a.top - b.top).map((entry) => entry.name);
}

test("retirer, vider, « Annuler » : tout revient, dans le même ordre", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const [rice, oil, soap] = await Promise.all(
    ["Riz", "Huile", "Savon"].map((word) =>
      stockedProduct(client, { stock: "50", price: "2500", name: `${word} panier ${marker}` }),
    ),
  );
  const names = [rice!.name, oil!.name, soap!.name];
  // Assez d'articles du même marqueur pour que la grille pousse le panier sous l'écran de
  // 800 px : la barre a alors une raison d'être, quel que soit le reste du catalogue.
  await Promise.all(
    Array.from({ length: 10 }, (_, index) =>
      stockedProduct(client, { stock: "5", price: "500", name: `Sucre panier ${marker} ${index}` }),
    ),
  );

  await login(page);
  await startWithEmptyCart(page, request);
  for (const name of names) await add(page, name);

  // Riz à 5, huile au prix changé avec un motif, savon avec une remise.
  const riceQty = page.getByRole("textbox", { name: `Quantité de ${rice!.name}` });
  await riceQty.fill("5");
  await riceQty.press("Enter");
  await page.getByRole("button", { name: new RegExp(`Changer le prix de ${oil!.name}`) }).click();
  const price = page.getByLabel("Prix pour cette vente, à l'unité");
  await price.fill("2000");
  await page.getByRole("button", { name: "Client fidèle" }).click();
  await page.getByRole("button", { name: "Appliquer ce prix" }).click();
  await expect(page.getByText("Client fidèle")).toBeVisible();
  await page.getByRole("button", { name: "Remise", exact: true }).last().click();
  const discount = page.getByLabel(`Remise sur ${soap!.name} en francs`);
  await discount.fill("300");
  await discount.press("Enter");
  await expect(page.getByRole("button", { name: /Remise de 300/ })).toBeVisible();

  // La barre du téléphone : visible tant que le panier n'est pas à l'écran. La recherche du
  // marqueur montre les 13 articles du parcours, le panier passe sous la grille.
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(`panier ${marker}`);
  await expect(page.getByRole("button", { name: /^Ajouter Sucre panier/ })).toHaveCount(10);
  await page.evaluate(() => window.scrollTo(0, 0));
  const bar = page.getByRole("region", { name: "Panier" });
  await expect(bar).toContainText("3 articles");
  await expect(bar).toContainText("Voir le panier");

  // Une ligne de 5, d'un geste, puis « Annuler ».
  await page.getByRole("button", { name: `Retirer ${rice!.name}` }).click();
  await expect(page.getByRole("textbox", { name: `Quantité de ${rice!.name}` })).toHaveCount(0);
  await expect(page.getByText("Article retiré")).toBeVisible();
  await page.getByRole("button", { name: "Annuler" }).click();
  await expect(page.getByRole("textbox", { name: `Quantité de ${rice!.name}` })).toHaveValue("5");
  expect(await cartOrder(page, names)).toEqual(names);

  // Tout le panier, puis « Annuler » : prix changé, motif et remise reviennent.
  await page.getByRole("button", { name: "Vider le panier" }).click();
  await expect(page.getByText("Touchez un article pour l'ajouter")).toBeVisible();
  await expect(page.getByText("Panier vidé")).toBeVisible();
  await expect(bar).toHaveCount(0);
  await page.getByRole("button", { name: "Annuler" }).click();
  await expect(page.getByRole("textbox", { name: `Quantité de ${soap!.name}` })).toBeVisible();
  expect(await cartOrder(page, names)).toEqual(names);
  await expect(page.getByRole("textbox", { name: `Quantité de ${rice!.name}` })).toHaveValue("5");
  await expect(page.getByText("Client fidèle")).toBeVisible();
  await expect(page.getByRole("button", { name: /Remise de 300/ })).toBeVisible();

  // Le bouton « Encaisser » à l'écran : la barre a disparu, elle ne le cache pas.
  const charge = page.getByRole("button", { name: /^Encaisser/ });
  await charge.scrollIntoViewIfNeeded();
  await expect(bar).toBeHidden();
  await expect(charge).toBeInViewport();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
});
