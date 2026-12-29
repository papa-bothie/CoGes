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
 * 17 décembre, point 7) : activer le dépôt, y ranger une livraison et la voir sur la page
 * Dépôt, transférer, vendre quand la boutique manque (le transfert en un geste), Stock →
 * carte Dépôt → page Dépôt → transfert → retour à 360 px en clair et en sombre, une
 * boutique Pro qui voit le dépôt comme une possibilité et une boutique repassée sur Pro qui
 * ne fait plus que vider son dépôt.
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
  await expect(page.getByRole("link", { name: /^Dépôt : 0 article, 0\sF, ouvrir$/ })).toBeVisible();
  await expect(page.getByText("Boutique", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Transférer" })).toBeVisible();
});

test("une livraison rangée au dépôt, vue sur la page Dépôt, puis transférée", async ({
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

  // La page Dépôt : la quantité reçue est le chiffre principal, la boutique en petit.
  await page.goto(`/inventory/depot?search=${encodeURIComponent(product.name)}`);
  const row = page.getByRole("link", { name: new RegExp(product.name) });
  await expect(row.getByText("Au dépôt : 10 pièces")).toBeVisible();
  await expect(row.getByText("En boutique : 2")).toBeVisible();
  // Sur Stock, la boutique en grand et « + 10 au dépôt » en petit.
  await page.goto(`/products?search=${encodeURIComponent(product.name)}`);
  const stockRow = page.getByRole("link", { name: new RegExp(product.name) }).first();
  await expect(stockRow.getByText("En boutique : 2 pièces")).toBeVisible();
  await expect(stockRow.getByText("+ 10 au dépôt")).toBeVisible();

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
  await expect(page.getByRole("link", { name: /^Dépôt :/ })).toHaveCount(0);
  await expect(page.getByText("Boutique", { exact: true })).toHaveCount(0);
  // Sans dépôt, la ligne sous le titre reste comme avant.
  await expect(page.getByText(/^\d+ articles? · [\d\s]+F$/)).toBeVisible();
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
      path: `../docs/design/captures/prompt-53/${scheme}/stock-pro.png`,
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
  test(`Stock, carte Dépôt et page Dépôt à 360 px, en ${scheme === "light" ? "clair" : "sombre"}`, async ({
    page,
    request,
  }) => {
    // Un dépôt vide au départ (les captures se rejouent à l'identique) : il revient en
    // boutique, se ferme, puis se rouvre.
    execFileSync("../deploy/scripts/e2e.sh", ["system", "reserve-off", DEPOT.slug], {
      stdio: "inherit",
    });
    const client = await ensureReserve(request, DEPOT);
    const dir = `../docs/design/captures/prompt-53/${scheme}`;
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 800 });
    await login(page, DEPOT);

    // Le dépôt vide.
    await page.goto("/inventory/depot");
    await expect(page.getByText("Le dépôt est vide")).toBeVisible();
    await expect(page.getByRole("link", { name: "Recevoir au dépôt" }).last()).toHaveAttribute(
      "href",
      "/inventory/receive?place=reserve&from=%2Finventory%2Fdepot",
    );
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await page.screenshot({ path: `${dir}/page-depot-vide.png` });

    const marker = crypto.randomUUID().slice(0, 6);
    const rice = await splitProduct(client, { store: 0, reserve: 6, name: `Riz ${marker}` });
    const oil = await splitProduct(client, { store: 8, reserve: 30, name: `Huile ${marker}` });

    // Stock = la boutique, la carte Dépôt sous « Nouvel article », au-dessus des raccourcis.
    await page.goto("/products");
    await expect(page.getByText("Boutique", { exact: true })).toBeVisible();
    const card = page.getByRole("link", {
      name: /^Dépôt : 2 articles, 21\s600\sF, \d+ à sortir, ouvrir$/,
    });
    await expect(card).toBeVisible();
    await expect(card).not.toContainText("unités");
    // Une ligne sous le titre : les articles et la valeur en boutique, sans total (ADR 0155).
    const line = page.getByText(/^\d+ articles · [\d\s]+F$/);
    await expect(line).toBeVisible();
    const inStore = await line.innerText();
    await expect(page.getByText(/Au total|Valeur du stock/)).toHaveCount(0);
    // Sous le titre, côte à côte, sur toute la largeur.
    const create = page.getByRole("link", { name: "Nouvel article" });
    const cardBox = (await card.boundingBox())!;
    const newBox = (await create.boundingBox())!;
    expect(Math.abs(cardBox.y - newBox.y)).toBeLessThan(2);
    expect(newBox.x).toBeLessThanOrEqual(17);
    expect(cardBox.x).toBeGreaterThan(newBox.x + newBox.width);
    expect(cardBox.x + cardBox.width).toBeGreaterThanOrEqual(343);
    expect(cardBox.x + cardBox.width).toBeLessThanOrEqual(360);
    // Dès 768 px : sur la ligne du titre, tout à droite.
    for (const width of [768, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      const wide = (await card.boundingBox())!;
      const title = (await page.getByRole("heading", { level: 1 }).boundingBox())!;
      const search = (await page.getByLabel("Chercher un article").first().boundingBox())!;
      expect(wide.y).toBeLessThan(title.y + title.height);
      expect(Math.abs(wide.x + wide.width - (search.x + search.width))).toBeLessThan(2);
      await noHorizontalScroll(page);
    }
    await page.setViewportSize({ width: 360, height: 800 });
    await expect(page.getByRole("heading", { name: /^À sortir du dépôt \(\d+\)$/ })).toBeVisible();
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await page.mouse.move(0, 0);
    await page.screenshot({ path: `${dir}/stock-boutique.png` });
    const riceRow = page.getByRole("link", { name: new RegExp(rice.name) }).first();
    await expect(riceRow.getByText("+ 6 au dépôt")).toBeVisible();
    // La liste : « À sortir du dépôt » en tête, la boutique en grand, « + N au dépôt ».
    await page
      .getByRole("heading", { name: /^À sortir du dépôt/ })
      .evaluate((node) => node.scrollIntoView({ block: "start" }));
    await page.screenshot({ path: `${dir}/stock-boutique-liste.png` });

    // La carte ouvre la page Dépôt.
    await card.click();
    await expect(page).toHaveURL(/\/inventory\/depot$/);
    await expect(page.getByRole("heading", { level: 1, name: "Dépôt" })).toBeVisible();
    const oilRow = page.getByRole("link", { name: new RegExp(oil.name) });
    await expect(oilRow.getByText("Au dépôt : 30 pièces")).toBeVisible();
    await expect(oilRow.getByText("En boutique : 8")).toBeVisible();
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    // « Recevoir au dépôt » et « Corriger le dépôt » côte à côte, de même hauteur.
    const receiveAt = (await page.getByRole("link", { name: "Recevoir au dépôt" }).boundingBox())!;
    const adjustAt = (await page.getByRole("link", { name: "Corriger le dépôt" }).boundingBox())!;
    expect(Math.abs(receiveAt.y - adjustAt.y)).toBeLessThan(2);
    expect(adjustAt.x).toBeGreaterThan(receiveAt.x);
    // Chacun sur une seule ligne de texte.
    expect(Math.abs(receiveAt.height - adjustAt.height)).toBeLessThan(2);
    expect(receiveAt.height).toBeLessThan(60);
    await page.mouse.move(0, 0);
    await page.screenshot({ path: `${dir}/page-depot.png` });

    // Transférer vers la boutique, puis retour à la page Dépôt, chiffres à jour.
    await page.getByRole("link", { name: "Transférer vers la boutique" }).click();
    await expect(page).toHaveURL(/\/inventory\/transfer\?from=/);
    await page.getByRole("searchbox", { name: "Chercher un autre article" }).fill(rice.name);
    await page.getByRole("button", { name: `+ ${rice.name}` }).click();
    await page.getByLabel(`Quantité de ${rice.name} à transférer`).fill("6");
    await page.getByRole("button", { name: "Transférer", exact: true }).click();
    await expect(page).toHaveURL(/\/inventory\/depot\?transfert=ok$/);
    await expect(page.getByText("Transfert enregistré : le dépôt est à jour.")).toBeVisible();
    await expect(page.getByRole("link", { name: new RegExp(rice.name) })).toHaveCount(0);
    await expect(page.getByText(/1 article · 30 unités/)).toBeVisible();
    await page.getByRole("link", { name: "Stock" }).first().click();
    // La marchandise est revenue en boutique : sa valeur aussi.
    await expect(line).toBeVisible();
    await expect(line).not.toHaveText(inStore);
    await expect(
      page.getByRole("link", { name: /^Dépôt : 1 article, 18\s000\sF, ouvrir$/ }),
    ).toBeVisible();

    // La fiche d'un article : chaque lieu avec son icône et sa couleur.
    await page.goto(`/products/${oil.id}`);
    const places = page.getByRole("region", { name: "Où est le stock" });
    await expect(places.getByText("En boutique 8")).toBeVisible();
    await expect(places.getByText("Au dépôt 30")).toBeVisible();
    await expect(places.getByText("Total 38")).toBeVisible();
    // Une valeur par lieu et le total, au gérant.
    await expect(places.getByText(/^·\s.+\sF$/)).toHaveCount(3);
    await noAxeViolation(page);
    await noHorizontalScroll(page);
    await places.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${dir}/fiche-article-lieux.png` });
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
    // La page Dépôt reste ouverte : seul « Transférer vers la boutique » y est proposé.
    await page.goto("/inventory/depot");
    await expect(page.getByText(/Votre dépôt contient encore 1 article/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Recevoir au dépôt" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Corriger le dépôt" })).toHaveCount(0);
    await noAxeViolation(page);
    await page.getByRole("link", { name: "Transférer vers la boutique" }).click();
    await expect(page).toHaveURL(/\/inventory\/transfer\?from=/);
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
