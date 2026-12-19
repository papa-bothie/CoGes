import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { createSalesperson, E2E, loginThroughUi, managerApi, type Credentials } from "./fixtures";

/**
 * Accueil réglable par rôle (prompt 48, bloc T, ADR 0146) : le gérant coche « Voir la caisse
 * du jour » pour le vendeur dans « Qui peut faire quoi » ; au prochain chargement de son
 * accueil, sans se reconnecter, le vendeur voit la caisse, sans lien vers « Argent ». Décochée,
 * elle disparaît. Même chose pour les dettes et le graphique. Téléphone à 360 px, axe.
 */
test.describe.configure({ timeout: 180_000, mode: "serial" });

const SELLER_ROLE = "vendeur";
// Libellés exacts des tuiles : sur une boutique neuve, les « Premiers pas » disent « suivre
// ce qu'on vous doit », qu'une recherche par sous-chaîne prenait pour la tuile.
const LINES = [
  { label: "Voir la caisse du jour", tile: "Dans la caisse", key: "home_cash" },
  { label: "Voir le total des dettes clients", tile: "On vous doit", key: "home_receivables" },
] as const;

let initial: string[] = [];
let roleId = "";

async function sellerAbilities(request: APIRequestContext) {
  const client = await managerApi(request, E2E);
  const grid = await client.get("/roles/abilities");
  const row = grid.roles.find((item: { name: string }) => item.name === SELLER_ROLE);
  return { client, id: row.role_id as string, abilities: row.abilities as string[] };
}

async function login(page: Page, credentials: Credentials) {
  await page.goto("/login");
  await loginThroughUi(page, credentials);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

/** La case d'une ligne pour le vendeur, dans le tableau (écran large). */
function cell(page: Page, line: string) {
  return page.getByRole("button", { name: `${line} : Vendeur`, exact: true }).first();
}

async function toggle(page: Page, line: string, pressed: boolean) {
  await page.goto("/settings/rights");
  const button = cell(page, line);
  await expect(button).toBeVisible();
  if ((await button.getAttribute("aria-pressed")) === String(pressed)) return;
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", String(pressed));
  await expect(page.getByText("Droits enregistrés.").first()).toBeVisible();
}

test.beforeAll(async ({ request }) => {
  const seller = await sellerAbilities(request);
  roleId = seller.id;
  initial = seller.abilities;
});

test.afterAll(async ({ request }) => {
  // Remet seulement les lignes de l'accueil : un autre parcours peut changer le même rôle.
  const { client, abilities } = await sellerAbilities(request);
  const ours = new Set<string>([...LINES.map((line) => line.key), "home_trend"]);
  const kept = abilities.filter((ability) => !ours.has(ability));
  const restored = initial.filter((ability) => ours.has(ability));
  await client.put(`/roles/${roleId}/abilities`, { abilities: [...kept, ...restored] });
});

test("le gérant coche, le vendeur voit ; il décoche, le vendeur ne voit plus", async ({
  browser,
  request,
}) => {
  const seller = await createSalesperson(request, E2E);
  const managerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const sellerContext = await browser.newContext({ viewport: { width: 360, height: 780 } });
  const manager = await managerContext.newPage();
  const phone = await sellerContext.newPage();
  await login(manager, E2E);
  await login(phone, seller);

  // Départ : le vendeur par défaut n'a ni caisse ni dettes sur l'accueil.
  for (const line of LINES) await toggle(manager, line.label, false);
  await phone.reload();
  await expect(
    phone.getByText("Vendu aujourd'hui").filter({ visible: true }).first(),
  ).toBeVisible();
  for (const line of LINES)
    await expect(phone.getByText(line.tile, { exact: true }).filter({ visible: true })).toHaveCount(
      0,
    );

  for (const line of LINES) {
    await toggle(manager, line.label, true);
    await phone.reload();
    const tile = phone.getByText(line.tile, { exact: true }).filter({ visible: true }).first();
    await expect(tile).toBeVisible();
    // Le chiffre seul : la tuile n'est pas un lien vers « Argent » ou « Encaisser ».
    expect(await tile.evaluate((node) => node.closest("a") === null)).toBe(true);
  }

  await expect
    .poll(() =>
      phone.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
  const audit = await new AxeBuilder({ page: phone })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(audit.violations).toEqual([]);

  for (const line of LINES) {
    await toggle(manager, line.label, false);
    await phone.reload();
    await expect(
      phone.getByText("Vendu aujourd'hui").filter({ visible: true }).first(),
    ).toBeVisible();
    await expect(phone.getByText(line.tile, { exact: true }).filter({ visible: true })).toHaveCount(
      0,
    );
  }

  await managerContext.close();
  await sellerContext.close();
});

test("le graphique de la semaine suit sa case", async ({ browser, request }) => {
  const seller = await createSalesperson(request, E2E);
  const managerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const sellerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const manager = await managerContext.newPage();
  const desk = await sellerContext.newPage();
  await login(manager, E2E);
  await login(desk, seller);
  const week = desk.getByRole("heading", { name: "Vos ventes des 7 derniers jours" });

  await toggle(manager, "Voir le graphique des ventes de la semaine", true);
  await desk.reload();
  await expect(week).toBeVisible();

  await toggle(manager, "Voir le graphique des ventes de la semaine", false);
  await desk.reload();
  await expect(desk.getByRole("heading", { name: "À surveiller", exact: true })).toBeVisible();
  await expect(week).toHaveCount(0);

  await managerContext.close();
  await sellerContext.close();
});
