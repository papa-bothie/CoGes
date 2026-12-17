import { execFileSync } from "node:child_process";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import {
  loginThroughUi,
  managerApi,
  stockedProduct,
  type Credentials,
  type ManagerApi,
} from "./fixtures";

/**
 * Le dépôt, les écrans (prompt 49, F2, ADR 0148 ; mots et écrans de l'amendement du
 * 17 décembre) : activer le dépôt, y ranger une livraison et la voir dans l'onglet « Au
 * dépôt », transférer, vendre quand la boutique manque (le transfert en un geste), les
 * onglets du Stock à 360 px en clair et en sombre, une boutique Pro qui voit le dépôt comme
 * une possibilité et une boutique repassée sur Pro qui ne fait plus que vider son dépôt.
 * Deux boutiques à part (`depot-e2e`, `depot-pro-e2e`) : le dépôt ne change aucun autre
 * parcours.
 */
test.describe.configure({ mode: "serial", timeout: 120_000 });

const PASSWORD = process.env.E2E_PASSWORD ?? "demo-coges-2026";
const DEPOT: Credentials = {
  slug: "depot-e2e",
  email: "gerant@depot-e2e.example.com",
  password: PASSWORD,
};
const DEPOT_PRO: Credentials = {
  slug: "depot-pro-e2e",
  email: "gerant@depot-pro-e2e.example.com",
  password: PASSWORD,
};
const PRO: Credentials = {
  slug: "offres-e2e",
  email: "gerant@offres-e2e.example.com",
  password: PASSWORD,
};

async function login(page: Page, credentials: Credentials) {
  await page.goto("/login");
  await loginThroughUi(page, credentials);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function noAxeViolation(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

/** À 360 px, le nom du premier article se voit sans défiler, au-dessus de la barre basse. */
async function firstRowVisible(page: Page) {
  const row = page.getByRole("tabpanel").locator('section a[href^="/products/"]').first();
  await expect(row).toBeVisible();
  const name = (await row.locator(".text-libelle").first().boundingBox())!;
  const bar = (await page.getByRole("navigation").last().boundingBox())!;
  expect(name.y + name.height).toBeLessThanOrEqual(bar.y);
}

async function noHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

type Location = { id: string; kind: "store" | "reserve"; is_active: boolean };

async function locations(client: ManagerApi): Promise<{ store: Location; reserve?: Location }> {
  const page = (await client.get("/inventory/locations?page_size=100")) as { items: Location[] };
  return {
    store: page.items.find((item) => item.kind === "store")!,
    reserve: page.items.find((item) => item.kind === "reserve" && item.is_active),
  };
}

/** Un article dont `reserve` unités sont au dépôt, le reste en boutique. */
async function splitProduct(
  client: ManagerApi,
  { store, reserve, name }: { store: number; reserve: number; name?: string },
) {
  const product = await stockedProduct(client, { stock: String(store + reserve), name });
  const places = await locations(client);
  if (reserve > 0) {
    await client.post("/inventory/transfers", {
      from_location_id: places.store.id,
      to_location_id: places.reserve!.id,
      lines: [{ product_id: product.id, qty: String(reserve) }],
      note: null,
    });
  }
  return product;
}

async function ensureReserve(request: APIRequestContext, company: Credentials) {
  const client = await managerApi(request, company);
  const places = await locations(client);
  if (!places.reserve) await client.post("/inventory/locations/reserve", {});
  return client;
}

test("le gérant Business active le dépôt depuis le Stock et les réglages", async ({ page }) => {
  // Rejouable sur une base déjà servie : le dépôt revient en boutique, puis se ferme.
  execFileSync("../deploy/scripts/e2e.sh", ["system", "reserve-off", DEPOT.slug], {
    stdio: "inherit",
  });
  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto("/products");
  await page.getByRole("link", { name: "Voir le réglage" }).click();
  await expect(page).toHaveURL(/\/settings#reserve$/);
  const block = page.getByRole("region", { name: "Dépôt" });
  await expect(block).toBeVisible();
  await block.getByRole("button", { name: "Activer le dépôt" }).click();
  await expect(block.getByText("Le dépôt est activé.")).toBeVisible();
  await noAxeViolation(page);
  await noHorizontalScroll(page);

  await page.goto("/products");
  await expect(page.getByRole("link", { name: "Voir le réglage" })).toHaveCount(0);
  await expect(page.getByRole("tablist", { name: "Où est le stock" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Transférer" })).toBeVisible();
});

test("une livraison rangée au dépôt, vue dans l'onglet « Au dépôt », puis transférée", async ({
  page,
  request,
}) => {
  const client = await ensureReserve(request, DEPOT);
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = await client.post("/suppliers", { name: `Fournisseur dépôt ${marker}` });
  const product = await stockedProduct(client, { stock: "2", name: `Huile dépôt ${marker}` });

  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto(`/inventory/receive?product=${product.id}`);
  await page.getByRole("button", { name: supplier.name }).click();
  const where = page.getByRole("group", { name: "Où rangez-vous cette livraison ?" });
  await where.getByRole("button", { name: "Au dépôt" }).click();
  await page.getByLabel(`Quantité : ${product.name}`).fill("10");
  await page.getByRole("button", { name: "Enregistrer la livraison" }).click();
  await expect(page.getByText("Rangée : au dépôt")).toBeVisible();

  // L'onglet « Au dépôt » : la quantité reçue est le chiffre principal, le total en petit.
  await page.goto(`/products?search=${encodeURIComponent(product.name)}`);
  await page.getByRole("tab", { name: /^Au dépôt/ }).click();
  await expect(page).toHaveURL(/place=reserve/);
  const row = page.getByRole("link", { name: new RegExp(product.name) });
  await expect(row.getByText("Au dépôt : 10 pièces")).toBeVisible();
  await expect(row.getByText("Total 12 pièces")).toBeVisible();
  await expect(page.getByRole("region", { name: "Au dépôt" })).toBeVisible();

  await page.goto(`/inventory/transfer?product=${product.id}`);
  await expect(page.getByText("Dépôt → Boutique").first()).toBeVisible();
  await page.getByLabel(`Quantité de ${product.name} à transférer`).fill("4");
  await expect(page.getByText("Dépôt 10 → 6, Boutique 2 → 6")).toBeVisible();
  await noAxeViolation(page);
  await noHorizontalScroll(page);
  await page.getByRole("button", { name: "Transférer", exact: true }).click();
  await expect(page.getByText("Transfert enregistré.")).toBeVisible();
  const history = page.getByRole("region", { name: "Derniers transferts" });
  await expect(history.getByText(new RegExp(`${product.name} 4`))).toBeVisible();
  await expect(history.getByText(/Gérant du dépôt/).first()).toBeVisible();

  const stock = await client.get(`/inventory/stock?product_id=${product.id}`);
  const line = stock.items[0] as {
    qty_on_hand: string;
    locations: { kind: string; qty_on_hand: string }[];
  };
  expect(line.qty_on_hand).toBe("12.000");
  expect(line.locations.find((place) => place.kind === "store")?.qty_on_hand).toBe("6.000");
});

test("vendre quand la boutique manque : le transfert en un geste, le panier gardé", async ({
  page,
  request,
}) => {
  const client = await ensureReserve(request, DEPOT);
  const marker = crypto.randomUUID().slice(0, 6);
  const product = await splitProduct(client, {
    store: 0,
    reserve: 5,
    name: `Sucre dépôt ${marker}`,
  });

  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto("/sales/new");
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(product.name);
  await page.getByRole("button", { name: `Ajouter ${product.name}` }).click();
  await expect(
    page.getByText(/Il n'en reste plus en boutique\. 5 pièces au dépôt\./),
  ).toBeVisible();
  const move = page.getByRole("button", { name: "Transférer 1 pièce et continuer" });
  await expect(move).toBeVisible();
  await noAxeViolation(page);
  await move.click();
  await expect(page.getByRole("textbox", { name: `Quantité de ${product.name}` })).toHaveValue("1");
  await expect(move).toHaveCount(0);

  const stock = await client.get(`/inventory/stock?product_id=${product.id}`);
  const places = stock.items[0].locations as { kind: string; qty_on_hand: string }[];
  expect(places.find((place) => place.kind === "store")?.qty_on_hand).toBe("1.000");
  expect(places.find((place) => place.kind === "reserve")?.qty_on_hand).toBe("4.000");
});

test("une boutique Pro voit le dépôt comme une possibilité, sans être gênée", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, PRO);
  await page.goto("/products");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("tablist")).toHaveCount(0);
  // Sans dépôt, la ligne sous le titre reste comme avant.
  await expect(page.getByText(/votre stock vaut/)).toBeVisible();
  await expect(page.getByText(/Au total \(boutique/)).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Voir le réglage" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Transférer" })).toHaveCount(0);
  const card = page.getByRole("region", { name: "Vous avez un dépôt ?" });
  await expect(card).toBeVisible();
  await expect(card.getByRole("link", { name: "Voir l'offre Business" })).toHaveAttribute(
    "href",
    "/settings/subscription",
  );
  await noAxeViolation(page);
  await noHorizontalScroll(page);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.screenshot({
      path: `../docs/design/captures/prompt-49/${scheme}/stock-pro.png`,
      fullPage: false,
    });
  }
  await page.emulateMedia({ colorScheme: "light" });
  // Masquée, elle ne revient pas au rechargement (30 jours, Vitest).
  await card.getByRole("button", { name: "Masquer ce conseil" }).click();
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Vous avez un dépôt ?" })).toHaveCount(0);

  // Aucun autre écran ne change : ni question de lieu, ni seuil en boutique.
  await page.goto("/inventory/receive");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("group", { name: "Où rangez-vous cette livraison ?" })).toHaveCount(
    0,
  );
  await page.goto("/inventory/adjust");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText("Où se trouve la marchandise ?")).toHaveCount(0);
  await page.goto("/products/new");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText("Seuil en boutique")).toHaveCount(0);

  await page.goto("/settings");
  const block = page.getByRole("region", { name: /Dépôt/ });
  await expect(block.getByText("Business", { exact: true })).toBeVisible();
  await expect(
    block.getByText("Rangez votre stock en boutique et au dépôt, transférez en un geste."),
  ).toBeVisible();
  await expect(block.getByRole("link", { name: "Passer à Business" })).toHaveAttribute(
    "href",
    "/settings/subscription",
  );
  await expect(block.getByRole("button", { name: "Activer le dépôt" })).toHaveCount(0);
  await noAxeViolation(page);
});

for (const scheme of ["light", "dark"] as const) {
  test(`les onglets du Stock à 360 px, en ${scheme === "light" ? "clair" : "sombre"}`, async ({
    page,
    request,
  }) => {
    const client = await ensureReserve(request, DEPOT);
    // De quoi remplir chaque onglet, et un article « à sortir du dépôt ».
    await splitProduct(client, {
      store: 0,
      reserve: 6,
      name: `Riz onglets ${crypto.randomUUID().slice(0, 6)}`,
    });
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 800 });
    await login(page, DEPOT);
    await page.goto("/products");
    const tablist = page.getByRole("tablist", { name: "Où est le stock" });
    await expect(tablist).toBeVisible();
    await page.getByRole("tab", { name: "Tout" }).click();
    const all = page.getByRole("tab", { name: /^Tout/ });
    await expect(all).toHaveAttribute("aria-selected", "true");
    const store = page.getByRole("tab", {
      name: /^En boutique, \d+ articles?, \d+ à sortir du dépôt/,
    });
    await expect(store).toBeVisible();
    await expect(page.getByText(/^Au total \(boutique \+ dépôt\) : \d+ articles/)).toBeVisible();
    const box = await store.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(56);
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    const dir = `../docs/design/captures/prompt-49/${scheme}`;
    await page.screenshot({ path: `${dir}/stock-tout.png` });

    // Les flèches : de « Tout » à « En boutique ».
    await all.focus();
    await page.keyboard.press("ArrowRight");
    await expect(store).toHaveAttribute("aria-selected", "true");
    await expect(page).toHaveURL(/place=store/);
    await expect(page.getByRole("region", { name: "En boutique" })).toBeVisible();
    await expect(page.getByRole("heading", { name: /^À sortir du dépôt \(\d+\)$/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Sortir .* du dépôt$/ }).first()).toBeVisible();
    await firstRowVisible(page);
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await page.screenshot({ path: `${dir}/stock-en-boutique.png` });

    await page.getByRole("tab", { name: /^Au dépôt/ }).click();
    const band = page.getByRole("region", { name: "Au dépôt" });
    await expect(band.getByRole("link", { name: "Transférer vers la boutique" })).toBeVisible();
    await firstRowVisible(page);
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await page.screenshot({ path: `${dir}/stock-au-depot.png` });

    // La barre reste en haut quand la liste défile.
    await page.mouse.wheel(0, 1500);
    await page.waitForTimeout(300);
    const top = (await tablist.boundingBox())!.y;
    expect(top).toBeGreaterThanOrEqual(-1);
    expect(top).toBeLessThan(120);
    await page.screenshot({ path: `${dir}/stock-barre-collante.png` });

    // Le choix est retenu : revenir au Stock rouvre « Au dépôt ».
    await page.goto("/dashboard");
    await page.goto("/products");
    await expect(page).toHaveURL(/place=reserve/);
    await page.getByRole("tab", { name: "Tout" }).click();
  });
}

test("repassée sur Pro : le dépôt se vide seulement vers la boutique", async ({
  page,
  request,
}) => {
  const client = await ensureReserve(request, DEPOT_PRO);
  // Un dépôt vide au départ : le bandeau compte exactement l'article de ce parcours.
  const places = await locations(client);
  const left = (await client.get("/inventory/stock?location=reserve&page_size=100")) as {
    items: { product_id: string; locations: { kind: string; qty_on_hand: string }[] }[];
  };
  if (left.items.length > 0) {
    await client.post("/inventory/transfers", {
      from_location_id: places.reserve!.id,
      to_location_id: places.store.id,
      lines: left.items.map((item) => ({
        product_id: item.product_id,
        qty: item.locations.find((place) => place.kind === "reserve")!.qty_on_hand,
      })),
      note: null,
    });
  }
  const product = await splitProduct(client, {
    store: 1,
    reserve: 3,
    name: `Lait dépôt ${crypto.randomUUID().slice(0, 6)}`,
  });
  execFileSync("../deploy/scripts/e2e.sh", ["system", "plan", DEPOT_PRO.slug, "starter"], {
    stdio: "inherit",
  });
  try {
    await page.setViewportSize({ width: 360, height: 800 });
    await login(page, DEPOT_PRO);
    await page.goto("/products");
    await expect(page.getByText(/Votre dépôt contient encore 1 article/)).toBeVisible();
    await page.getByRole("link", { name: "Transférer vers la boutique" }).first().click();
    await expect(page).toHaveURL(/\/inventory\/transfer$/);
    await expect(page.getByText("Dépôt → Boutique").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Inverser le sens" })).toHaveCount(0);

    await page.goto(`/inventory/transfer?product=${product.id}`);
    await page.getByLabel(`Quantité de ${product.name} à transférer`).fill("3");
    await page.getByRole("button", { name: "Transférer", exact: true }).click();
    await expect(page.getByText("Transfert enregistré.")).toBeVisible();
    await noAxeViolation(page);
    await page.goto("/products");
    await expect(page.getByText(/Votre dépôt contient encore/)).toHaveCount(0);
  } finally {
    execFileSync("../deploy/scripts/e2e.sh", ["system", "plan", DEPOT_PRO.slug, "business"], {
      stdio: "inherit",
    });
  }
});
