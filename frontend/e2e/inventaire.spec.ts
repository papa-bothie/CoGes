import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import {
  loginThroughUi,
  managerApi,
  stockedProduct,
  type Credentials,
  type ManagerApi,
} from "./fixtures";

/**
 * L'inventaire physique (prompt 54, bloc I, ADR 0157), sur un téléphone de 360 px : ouvrir,
 * compter au scanner et à la main, voir les écarts, valider, lire le rapport. Une boutique à
 * part (`inventaire-e2e`) ; une boutique Pro (`offres-e2e`) ne voit que la carte Business.
 */
test.use({
  permissions: ["camera"],
  launchOptions: {
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  },
});
test.describe.configure({ timeout: 120_000 });

const PASSWORD = process.env.E2E_PASSWORD ?? "demo-coges-2026";
const SHOP: Credentials = {
  slug: "inventaire-e2e",
  email: "gerant@inventaire-e2e.example.com",
  password: PASSWORD,
};
const PRO: Credentials = {
  slug: "offres-e2e",
  email: "gerant@offres-e2e.example.com",
  password: PASSWORD,
};
const CODE = "6111234567895";

async function open(page: Page, shop: Credentials, scheme: "light" | "dark" = "light") {
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/login");
  await loginThroughUi(page, shop);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function clean(page: Page) {
  // Le message du kit s'efface seul ; son contraste est suivi ailleurs.
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 15_000 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.flatMap((violation) =>
      violation.nodes.map((node) => `${violation.id} : ${node.html} ${node.failureSummary}`),
    ),
  ).toEqual([]);
}

async function capture(page: Page, scheme: string, name: string) {
  await page.screenshot({
    path: `../docs/design/captures/prompt-54/${scheme}/${name}.png`,
    fullPage: true,
    animations: "disabled",
  });
}

/** Lecteur natif simulé : la caméra « lit » le code que le test lui donne. */
async function simulatedReader(page: Page) {
  await page.addInitScript(() => {
    const state = window as unknown as { __scanCode: string | null; BarcodeDetector: unknown };
    state.__scanCode = null;
    state.BarcodeDetector = class {
      async detect(video: HTMLVideoElement) {
        const code = state.__scanCode;
        if (!code || video.readyState < 2) return [];
        state.__scanCode = null;
        return [{ rawValue: code }];
      }
    };
  });
}

/** Aucun inventaire ne reste ouvert d'un essai précédent. */
async function closeOpenCounts(client: ManagerApi) {
  const counts = (await client.get("/stock-counts?page_size=100")) as {
    items: { id: string; status: string }[];
  };
  for (const count of counts.items) {
    if (count.status === "open") await client.post(`/stock-counts/${count.id}/abandon`, {});
  }
}

async function onHand(client: ManagerApi, productId: string): Promise<number> {
  const [line] = (await client.get(`/inventory/stock?product_id=${productId}`)).items;
  return Number(line.qty_on_hand);
}

for (const scheme of ["light", "dark"] as const) {
  test(`ouvrir, scanner, compter, valider (${scheme})`, async ({ page, request }) => {
    const client = await managerApi(request, SHOP);
    await closeOpenCounts(client);
    const marker = crypto.randomUUID().slice(0, 6);
    const rice = await stockedProduct(client, { stock: "10", name: `Riz ${marker}` });
    const oil = await stockedProduct(client, { stock: "4", name: `Huile ${marker}` });
    const code = scheme === "light" ? CODE : "6111234567802";
    // Une nouvelle exécution sur la même base : le code revient à l'article d'aujourd'hui.
    const before = (await client.get(`/products?search=${code}&page_size=5`)) as {
      items: { id: string; barcode: string | null }[];
    };
    for (const item of before.items) {
      if (item.barcode === code) await client.patch(`/products/${item.id}`, { barcode: null });
    }
    await client.patch(`/products/${rice.id}`, { barcode: code });

    await simulatedReader(page);
    await open(page, SHOP, scheme);
    await page.goto("/products");
    await page.getByRole("link", { name: "Inventaire", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Inventaire" })).toBeVisible();
    await page.getByRole("link", { name: "Nouvel inventaire" }).click();
    await expect(page.getByRole("checkbox")).toBeChecked();
    await clean(page);
    await capture(page, scheme, "inventaire-nouveau");
    await page.getByRole("button", { name: "Commencer l'inventaire" }).click();
    await expect(page.getByRole("heading", { name: /^Inventaire n° \d+$/ })).toBeVisible();

    // Au scanner : 8 comptés sur 10.
    await page.getByRole("button", { name: "Scanner un article" }).click();
    await page.evaluate((value) => {
      (window as unknown as { __scanCode: string }).__scanCode = value;
    }, code);
    const quantity = page.getByLabel(`Quantité comptée : ${rice.name}`);
    await expect(quantity).toBeFocused();
    await quantity.fill("8");
    await clean(page);
    await capture(page, scheme, "inventaire-compter");

    // Quittée puis rouverte, la page retrouve la saisie (ADR 0101).
    await page.waitForTimeout(600);
    await page.reload();
    await expect(page.getByText("Brouillon retrouvé")).toBeVisible();
    await expect(quantity).toHaveValue("8");
    await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
    await expect(
      page.getByText(new RegExp(`^${rice.name} : 8 pièces compté, écart −2`)),
    ).toBeVisible();

    // À la main : le compte est bon.
    await page.getByRole("combobox").fill(oil.name);
    await page.getByRole("option", { name: new RegExp(oil.name) }).click();
    await page.getByLabel(`Quantité comptée : ${oil.name}`).fill("4");
    await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
    await expect(page.getByText(new RegExp(`^${oil.name} : 4 pièces compté`))).toBeVisible();
    expect(await onHand(client, rice.id)).toBe(10);

    await page.getByRole("button", { name: "Voir les écarts" }).click();
    await expect(page.getByText("Attendu 10 pièces · Compté 8 pièces")).toBeVisible();
    await expect(page.getByText(/1\s200/).first()).toBeVisible();
    // La valeur de l'écart ne recouvre pas « Compté 8 pièces ».
    const row = page.getByRole("button", { name: new RegExp(`^${rice.name}`) });
    const [left, right] = await row
      .locator(":scope > span")
      .evaluateAll((parts) => parts.map((part) => part.getBoundingClientRect().toJSON()));
    expect(left!.right <= right!.left || left!.bottom <= right!.top).toBe(true);
    expect(await row.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
    await clean(page);
    await capture(page, scheme, "inventaire-ecarts");

    await page.getByRole("button", { name: "Valider l'inventaire" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("Le stock de 1 article sera corrigé d'un coup.");
    await clean(page);
    await capture(page, scheme, "inventaire-valider");
    const confirm = dialog.getByRole("button", { name: "Valider", exact: true });
    expect((await confirm.boundingBox())!.height).toBeGreaterThanOrEqual(48);
    await confirm.click();
    await expect(page.getByText("Validé", { exact: true })).toBeVisible();
    expect(await onHand(client, rice.id)).toBe(8);
    expect(await onHand(client, oil.id)).toBe(4);

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Rapport en PDF" }).click();
    expect((await download).suggestedFilename()).toMatch(/^Rapport-inventaire-\d+-.*\.pdf$/);
    await clean(page);

    // La correction est au journal du stock, et ne s'annule pas.
    await page.goto("/inventory");
    const movement = page.getByRole("listitem").filter({ hasText: rice.name });
    await expect(movement.filter({ hasText: "−2" })).toBeVisible();
    await expect(
      movement.filter({ hasText: "−2" }).getByRole("button", { name: "Corriger" }),
    ).toHaveCount(0);
  });
}

test("la feuille Excel se télécharge, et un mauvais fichier est expliqué", async ({
  page,
  request,
}) => {
  const client = await managerApi(request, SHOP);
  await closeOpenCounts(client);
  const product = await stockedProduct(client, { stock: "5" });
  const count = await client.post("/stock-counts", {});
  const [line] = (await client.get(`/stock-counts/${count.id}/lines?product_id=${product.id}`))
    .items;

  await open(page, SHOP);
  await page.goto(`/inventory/counts/${count.id}`);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Feuille Excel" }).click();
  expect((await download).suggestedFilename()).toMatch(/^Feuille-de-comptage-\d+-.*\.xlsx$/);

  await page.getByRole("button", { name: "Envoyer la feuille remplie" }).click();
  const send = (rows: string) =>
    page
      .getByLabel("Choisir le fichier")
      .first()
      .setInputFiles({
        name: "feuille.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(`Identifiant;Compté\n${rows}\n`),
      });
  await send(`${line.id};quatre`);
  await expect(page.getByText(/Ligne 2 : « quatre » n'est pas une quantité/)).toBeVisible();
  await clean(page);
  await send(`${line.id};4`);
  await expect(page.getByText("Ce qui sera enregistré")).toBeVisible();
  await clean(page);
  await capture(page, "light", "inventaire-feuille");
  await page.getByRole("button", { name: "Enregistrer ce comptage" }).click();
  await expect(page.getByText("1 article enregistré.")).toBeVisible();

  await page.getByRole("button", { name: "Abandonner" }).click();
  await page.getByRole("button", { name: "Abandonner l'inventaire" }).click();
  await expect(page.getByText("Abandonné", { exact: true })).toBeVisible();
  expect(await onHand(client, product.id)).toBe(5);
});

test("en Pro, l'inventaire est annoncé avec Business, jamais une erreur", async ({ page }) => {
  await open(page, PRO);
  await page.goto("/inventory/counts");
  await expect(page.getByText("Disponible avec Business")).toBeVisible();
  await expect(page.getByRole("link", { name: "Nouvel inventaire" })).toHaveCount(0);
  await clean(page);
});
