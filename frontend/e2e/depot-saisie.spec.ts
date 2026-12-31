import { execFileSync } from "node:child_process";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { loginThroughUi, managerApi, type Credentials, type ManagerApi } from "./fixtures";

/**
 * Rapports et saisie par lieu (prompt 49, F3, ADR 0149) : un nouvel article rangé au
 * dépôt, « Cet article existe déjà » puis « Ajouter du stock » (la livraison préremplie)
 * ou « Créer quand même », l'import des articles avec la colonne « Lieu » (et son refus
 * sans dépôt), les trois états du stock et l'historique des transferts téléchargés. À
 * 360 px, axe compris, sur la boutique à part `depot-e2e`.
 */
test.describe.configure({ mode: "serial", timeout: 120_000 });

const DEPOT: Credentials = {
  slug: "depot-e2e",
  email: "gerant@depot-e2e.example.com",
  password: process.env.E2E_PASSWORD ?? "demo-coges-2026",
};

type Line = {
  product_id: string;
  name: string;
  locations: { kind: "store" | "reserve"; qty_on_hand: string }[];
};

async function login(page: Page) {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, DEPOT);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function noAxeViolation(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

async function noHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function withDepot(request: APIRequestContext): Promise<ManagerApi> {
  const client = await managerApi(request, DEPOT);
  const places = (await client.get("/inventory/locations?page_size=100")) as {
    items: { kind: string; is_active: boolean }[];
  };
  if (!places.items.some((item) => item.kind === "reserve" && item.is_active)) {
    await client.post("/inventory/locations/reserve", {});
  }
  return client;
}

async function placesOf(client: ManagerApi, name: string): Promise<Record<string, number>> {
  const page = (await client.get(`/inventory/stock?search=${encodeURIComponent(name)}`)) as {
    items: Line[];
  };
  const line = page.items.find((item) => item.name === name);
  // Pas encore importé : rien, `expect.poll` redemande.
  if (!line) return {};
  return Object.fromEntries(line.locations.map((p) => [p.kind, Number(p.qty_on_hand)]));
}

async function fillArticle(page: Page, name: string, qty: string) {
  await page.getByLabel("Nom de l'article").fill(name);
  await page.getByLabel("Prix de vente (F)").fill("1500");
  await page.getByLabel("Prix d'achat (facultatif)").fill("900");
  const stock = page.getByLabel("Quantité en stock");
  await stock.fill(qty);
}

test("un nouvel article rangé au dépôt", async ({ page, request }) => {
  const client = await withDepot(request);
  await login(page);
  const name = `Sucre dépôt ${crypto.randomUUID().slice(0, 6)}`;
  await page.goto("/products/new");
  await fillArticle(page, name, "12");
  const depot = page.getByRole("button", { name: "Au dépôt" });
  await expect(page.getByText("Où ranger ce stock ?")).toBeVisible();
  await depot.click();
  await expect(depot).toHaveAttribute("aria-pressed", "true");
  await noAxeViolation(page);
  await noHorizontalScroll(page);
  await page.getByRole("button", { name: "Enregistrer l'article" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(name) })).toBeVisible();
  expect(await placesOf(client, name)).toEqual({ store: 0, reserve: 12 });
});

test("« Cet article existe déjà » : ajouter du stock, ou créer quand même", async ({
  page,
  request,
}) => {
  const client = await withDepot(request);
  const tag = crypto.randomUUID().slice(0, 6);
  const name = `Riz brisé ${tag} 25 kg`;
  await client.post("/inventory/products", {
    name,
    unit: "sac",
    unit_price: "15500",
    cost_price: "14000",
    is_stock_tracked: true,
    default_tax_rate: null,
    tax_exempt: false,
    opening_qty: "8",
  });
  await login(page);

  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto(`/products/new?theme=${scheme}`);
    // Ni majuscules, ni accents, ni espaces : c'est le même article.
    await fillArticle(page, `RIZ BRISE ${tag.toUpperCase()} 25KG`, "3");
    await page.getByRole("button", { name: "Au dépôt" }).click();
    await page.getByRole("button", { name: "Enregistrer l'article" }).click();
    const alert = page.getByRole("alert").filter({ hasText: "Cet article existe déjà" });
    await expect(alert).toBeVisible();
    await expect(alert).toContainText(name);
    // Rien au dépôt pour cet article : seulement « En boutique 8 sacs ».
    await expect(alert).toContainText("En boutique 8 sacs");
    await expect(alert).not.toContainText("Au dépôt");
    await expect(page.getByRole("button", { name: "Enregistrer l'article" })).toBeHidden();
    await expect(alert).toBeInViewport();
    // Le bouton reste dans la carte de l'article, même à 360 px.
    const card = alert.getByRole("listitem");
    const button = card.getByRole("link", { name: "Ajouter du stock à cet article" });
    const [cardBox, buttonBox] = [(await card.boundingBox())!, (await button.boundingBox())!];
    expect(buttonBox.x + buttonBox.width).toBeLessThanOrEqual(cardBox.x + cardBox.width);
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await page.waitForTimeout(400);
    await page.screenshot({
      path: `../docs/design/captures/prompt-49/${scheme}/nouvel-article-doublon.png`,
    });
  }

  await page.getByRole("link", { name: "Ajouter du stock à cet article" }).click();
  await expect(page).toHaveURL(/\/inventory\/receive\?product=.*&qty=3&place=reserve/);
  await expect(page.getByText(name).first()).toBeVisible();
  // La quantité tapée et le lieu choisi sont repris : rien à retaper.
  await expect(page.getByLabel(`Quantité : ${name}`)).toHaveValue("3");
  await expect(
    page
      .getByRole("group", { name: "Où rangez-vous cette livraison ?" })
      .getByRole("button", { name: "Au dépôt" }),
  ).toHaveAttribute("aria-pressed", "true");

  await page.goto("/products/new");
  const other = `Riz brisé ${tag} 25 kg`;
  await fillArticle(page, other.toLowerCase(), "2");
  await page.getByRole("button", { name: "Enregistrer l'article" }).click();
  await page.getByRole("button", { name: "Créer quand même" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(other.toLowerCase()) })).toBeVisible();
});

test("l'import range le stock initial par la colonne « Lieu »", async ({ page, request }) => {
  const tag = crypto.randomUUID().slice(0, 6);
  const csv = (rows: string[]) => ({
    name: "articles.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      ["Nom;Prix de vente;Unité;Prix d'achat;Stock initial;Lieu", ...rows].join("\n"),
      "utf-8",
    ),
  });
  // Sans dépôt : « Dépôt » est refusé, la ligne le dit.
  execFileSync("../deploy/scripts/e2e.sh", ["system", "reserve-off", DEPOT.slug], {
    stdio: "inherit",
  });
  await login(page);
  await page.goto("/settings/files");
  await page.locator('input[type="file"]').setInputFiles(csv([`Sel ${tag};200;sac;100;4;Dépôt`]));
  await expect(
    page.getByRole("status").filter({ hasText: "demande l'offre Business" }),
  ).toBeVisible();

  const client = await withDepot(request);
  await page.reload();
  await expect(page.getByText(/La colonne « Lieu » range le stock initial/)).toBeVisible();
  await page
    .locator('input[type="file"]')
    .setInputFiles(csv([`Sel ${tag};200;sac;100;4;Dépôt`, `Thé ${tag};300;pièce;200;7;`]));
  const checked = page.getByRole("status").filter({ hasText: /2 articles/ });
  await expect(checked).toBeVisible();
  await noAxeViolation(page);
  await noHorizontalScroll(page);
  await checked.getByRole("button").click();
  await expect.poll(() => placesOf(client, `Sel ${tag}`)).toEqual({ store: 0, reserve: 4 });
  expect(await placesOf(client, `Thé ${tag}`)).toEqual({ store: 7, reserve: 0 });
});

test("les états du stock par lieu et l'historique des transferts se téléchargent", async ({
  page,
  request,
}) => {
  await withDepot(request);
  await login(page);
  await page.goto("/products");
  await page.getByRole("button", { name: "Imprimer la situation du stock" }).click();
  const exports = page.getByRole("dialog", { name: "Situation du stock" });
  const files: string[] = [];
  for (const place of ["En boutique", "Au dépôt", "Tout"]) {
    await exports.getByRole("button", { name: place, exact: true }).click();
    const download = page.waitForEvent("download");
    await exports.getByRole("button", { name: "Exporter en PDF" }).click();
    files.push((await download).suggestedFilename());
  }
  expect(files.map((file) => file.split("-20")[0])).toEqual([
    "Stock-boutique",
    "Stock-depot",
    "Stock-boutique-et-depot",
  ]);
  const sheet = page.waitForEvent("download");
  await exports.getByRole("button", { name: "Exporter en Excel" }).click();
  expect((await sheet).suggestedFilename()).toMatch(/^Stock-boutique-et-depot-.*\.xlsx$/);
  await noAxeViolation(page);

  await page.goto("/inventory/depot");
  const depotExports = page.getByRole("region", { name: "Pour votre comptable" });
  await expect(depotExports.getByText("Le dépôt à ce jour")).toBeVisible();
  const history = page.waitForEvent("download");
  await depotExports
    .getByRole("region", { name: "Historique des transferts" })
    .getByRole("button", { name: "Exporter en Excel" })
    .click();
  expect((await history).suggestedFilename()).toMatch(/^Transferts-.*\.xlsx$/);
  await noAxeViolation(page);
  await noHorizontalScroll(page);
});
