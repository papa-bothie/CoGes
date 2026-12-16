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
 * Dépôt-réserve, les écrans (prompt 49, F2, ADR 0148) : activer la réserve, y ranger une
 * livraison, transférer, vendre quand le magasin manque (le transfert en un geste), une
 * boutique Pro inchangée et une boutique repassée sur Pro qui ne fait plus que vider sa
 * réserve. Deux boutiques à part (`depot-e2e`, `depot-pro-e2e`) : la Réserve ne change
 * aucun autre parcours.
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

/** Un article dont `inReserve` unités sont en réserve, le reste au magasin. */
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

test("le gérant Business active la réserve depuis le Stock et les réglages", async ({ page }) => {
  // Rejouable sur une base déjà servie : la réserve revient au magasin, puis se ferme.
  execFileSync("../deploy/scripts/e2e.sh", ["system", "reserve-off", DEPOT.slug], {
    stdio: "inherit",
  });
  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto("/products");
  await page.getByRole("link", { name: "Voir le réglage" }).click();
  await expect(page).toHaveURL(/\/settings#reserve$/);
  const block = page.getByRole("region", { name: "Réserve" });
  await expect(block).toBeVisible();
  await block.getByRole("button", { name: "Activer la réserve" }).click();
  await expect(block.getByText("La réserve est activée.")).toBeVisible();
  await noAxeViolation(page);
  await noHorizontalScroll(page);

  await page.goto("/products");
  await expect(page.getByRole("link", { name: "Voir le réglage" })).toHaveCount(0);
  await expect(page.getByRole("group", { name: "Lieu" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Transférer" })).toBeVisible();
});

test("une livraison rangée en réserve, puis transférée au magasin", async ({ page, request }) => {
  const client = await ensureReserve(request, DEPOT);
  const marker = crypto.randomUUID().slice(0, 6);
  const supplier = await client.post("/suppliers", { name: `Fournisseur réserve ${marker}` });
  const product = await stockedProduct(client, { stock: "2", name: `Huile réserve ${marker}` });

  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto(`/inventory/receive?product=${product.id}`);
  await page.getByRole("button", { name: supplier.name }).click();
  const where = page.getByRole("group", { name: "Où rangez-vous cette livraison ?" });
  await where.getByRole("button", { name: "Réserve" }).click();
  await page.getByLabel(`Quantité : ${product.name}`).fill("10");
  await page.getByRole("button", { name: "Enregistrer la livraison" }).click();
  await expect(page.getByText("Rangée : Réserve")).toBeVisible();

  await page.goto(`/products?place=reserve&search=${encodeURIComponent(product.name)}`);
  await expect(page.getByText("Magasin 2 · Réserve 10 · Total 12")).toBeVisible();

  await page.goto(`/inventory/transfer?product=${product.id}`);
  await expect(page.getByText("Réserve → Magasin").first()).toBeVisible();
  await page.getByLabel(`Quantité de ${product.name} à transférer`).fill("4");
  await expect(page.getByText("Réserve 10 → 6, Magasin 2 → 6")).toBeVisible();
  await noAxeViolation(page);
  await noHorizontalScroll(page);
  await page.getByRole("button", { name: "Transférer", exact: true }).click();
  await expect(page.getByText("Transfert enregistré.")).toBeVisible();
  const history = page.getByRole("region", { name: "Derniers transferts" });
  await expect(history.getByText(new RegExp(`${product.name} 4`))).toBeVisible();
  await expect(history.getByText(/Gérant de la réserve/).first()).toBeVisible();

  const stock = await client.get(`/inventory/stock?product_id=${product.id}`);
  const line = stock.items[0] as {
    qty_on_hand: string;
    locations: { kind: string; qty_on_hand: string }[];
  };
  expect(line.qty_on_hand).toBe("12.000");
  expect(line.locations.find((place) => place.kind === "store")?.qty_on_hand).toBe("6.000");
});

test("vendre quand le magasin manque : le transfert en un geste, le panier gardé", async ({
  page,
  request,
}) => {
  const client = await ensureReserve(request, DEPOT);
  const marker = crypto.randomUUID().slice(0, 6);
  const product = await splitProduct(client, {
    store: 0,
    reserve: 5,
    name: `Sucre réserve ${marker}`,
  });

  await page.setViewportSize({ width: 360, height: 800 });
  await login(page, DEPOT);
  await page.goto("/sales/new");
  await page.getByRole("searchbox", { name: "Chercher un article" }).fill(product.name);
  await page.getByRole("button", { name: `Ajouter ${product.name}` }).click();
  await expect(
    page.getByText(/Il n'en reste plus au magasin\. 5 pièces dans la réserve\./),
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

test("une boutique Pro ne voit rien de la réserve", async ({ page }) => {
  await login(page, PRO);
  await page.goto("/products");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("group", { name: "Lieu" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Voir le réglage" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Transférer" })).toHaveCount(0);
  await page.goto("/settings");
  const block = page.getByRole("region", { name: "Réserve" });
  await expect(block.getByText("Disponible avec l'offre Business.")).toBeVisible();
  await expect(block.getByRole("button", { name: "Activer la réserve" })).toHaveCount(0);
});

test("repassée sur Pro : la réserve se vide seulement vers le magasin", async ({
  page,
  request,
}) => {
  const client = await ensureReserve(request, DEPOT_PRO);
  // Une réserve vide au départ : le bandeau compte exactement l'article de ce parcours.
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
    name: `Lait réserve ${crypto.randomUUID().slice(0, 6)}`,
  });
  execFileSync("../deploy/scripts/e2e.sh", ["system", "plan", DEPOT_PRO.slug, "starter"], {
    stdio: "inherit",
  });
  try {
    await page.setViewportSize({ width: 360, height: 800 });
    await login(page, DEPOT_PRO);
    await page.goto("/products");
    await expect(page.getByText(/Votre réserve contient encore 1 article/)).toBeVisible();
    await page.getByRole("link", { name: "Transférer vers le magasin" }).click();
    await expect(page).toHaveURL(/\/inventory\/transfer$/);
    await expect(page.getByText("Réserve → Magasin").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Inverser le sens" })).toHaveCount(0);

    await page.goto(`/inventory/transfer?product=${product.id}`);
    await page.getByLabel(`Quantité de ${product.name} à transférer`).fill("3");
    await page.getByRole("button", { name: "Transférer", exact: true }).click();
    await expect(page.getByText("Transfert enregistré.")).toBeVisible();
    await noAxeViolation(page);
    await page.goto("/products");
    await expect(page.getByText(/Votre réserve contient encore/)).toHaveCount(0);
  } finally {
    execFileSync("../deploy/scripts/e2e.sh", ["system", "plan", DEPOT_PRO.slug, "business"], {
      stdio: "inherit",
    });
  }
});
