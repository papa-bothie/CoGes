import { execFileSync } from "node:child_process";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, LEGAL_HEADING, loginThroughUi, managerApi, type Credentials } from "./fixtures";

/**
 * Pages légales (prompt 36, ADR 0117) : `/conditions` et `/confidentialite` s'ouvrent sans
 * connexion et sans un appel à l'API ; `/cgu` et `/cgv` y mènent ; un gérant accepte une fois
 * les textes au premier login, plus ensuite, et de nouveau quand une version l'exige ; un
 * vendeur n'est jamais arrêté (ADR 0153). Lot A
 * (ADR 0130) : plus de liens ailleurs qu'au moment d'accepter (et « Confidentialité » au pied
 * de la vitrine).
 */
test.describe.configure({ timeout: 90_000 });

const WHAT_CHANGED = /^Nos conditions sont à jour : nouvelles offres Pro et Business/;

const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function axe(page: Page) {
  const result = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
  expect(result.violations).toEqual([]);
}

test.describe("textes publics", () => {
  for (const [path, title] of [
    ["/conditions", "Conditions générales d'utilisation et de vente"],
    ["/confidentialite", "Politique de confidentialité"],
  ] as const) {
    test(`${path} s'ouvre en navigation privée, sans appel à l'API`, async ({ browser }) => {
      // Contexte neuf : aucun cookie, aucun stockage, aucun worker (navigation privée).
      const context = await browser.newContext();
      const page = await context.newPage();
      const apiCalls: string[] = [];
      page.on("request", (request) => {
        if (new URL(request.url()).pathname.startsWith("/api/")) apiCalls.push(request.url());
      });
      const response = await page.goto(path);
      expect(response?.status()).toBe(200);
      await expect(page).toHaveURL(new RegExp(`${path}$`));
      await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
      await expect(page.getByText(/^Version du \d{2}\/\d{2}\/\d{4}$/)).toBeVisible();
      await expect(page.getByRole("table").first()).toBeVisible();
      await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "index, follow");
      await page.waitForLoadState("networkidle");
      expect(apiCalls).toEqual([]);
      await context.close();
    });
  }

  test("/cgu et /cgv mènent pour de bon à /conditions", async ({ request }) => {
    for (const path of ["/cgu", "/cgv"]) {
      const response = await request.get(path, { maxRedirects: 0 });
      expect(response.status()).toBe(308);
      expect(response.headers()["location"]).toBe("/conditions");
    }
  });

  // Pages toujours claires (prompt 39, ADR 0123), même ouvertes depuis l'application en sombre.
  test("lisible sur téléphone, appareil en clair ou en sombre : aucun défilement de la page", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      for (const path of ["/conditions", "/confidentialite"]) {
        await page.goto(path);
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        );
        expect(overflow, `${path} (${scheme})`).toBeLessThanOrEqual(0);
        await expect(page.locator("html")).not.toHaveClass(/\bdark\b/);
        // Le tableau défile dans son cadre, accessible au clavier.
        await expect(page.getByRole("region").first()).toHaveAttribute("tabindex", "0");
        await axe(page);
      }
    }
  });

  // Lot A (ADR 0130) : les textes ne se lisent qu'au moment de les accepter.
  test("aucun lien légal sur les pages d'entrée ; « Confidentialité » seul au pied de la vitrine", async ({
    page,
  }) => {
    for (const path of ["/login", "/inscription", "/verification"]) {
      await page.goto(path);
      await expect(page.getByRole("navigation", { name: "Textes légaux" })).toHaveCount(0);
      // Seuls les liens de la case d'acceptation (inscription), ouverts dans un nouvel onglet.
      const legal = page.locator('a[href="/conditions"], a[href="/confidentialite"]');
      await expect(legal.and(page.locator(':not([target="_blank"])'))).toHaveCount(0);
      if (path === "/inscription") await expect(legal).toHaveCount(2);
    }
    await page.goto("/");
    await expect(page.locator('a[href="/conditions"]')).toHaveCount(0);
    const footer = page.getByRole("contentinfo");
    await footer.getByRole("link", { name: "Confidentialité" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: "Politique de confidentialité" }),
    ).toBeVisible();
  });
});

test.describe("acceptation", () => {
  test.describe.configure({ mode: "serial" });
  const created: string[] = [];
  let manager: Credentials;
  let seller: Credentials;

  test.beforeAll(async ({ request }) => {
    const client = await managerApi(request);
    const roles = await client.get("/roles?page_size=50");
    const create = async (name: string): Promise<Credentials> => {
      const role = roles.items.find((item: { name: string }) => item.name === name);
      const email = `legal-${name}-${Date.now()}@${E2E.slug}.example.com`;
      const password = `${E2E.slug}-${name}-textes-2026`;
      const user = await client.post("/users", {
        email,
        full_name: "Compte des textes",
        password,
        role_ids: [role.id],
      });
      created.push(user.id as string);
      return { slug: E2E.slug, email, password };
    };
    manager = await create("gerant");
    seller = await create("vendeur");
  });

  test.afterAll(async ({ request }) => {
    const client = await managerApi(request);
    for (const id of created) await client.patch(`/users/${id}`, { is_active: false });
  });

  async function signIn(page: Page, who = manager) {
    await page.goto("/login");
    await loginThroughUi(page, who, { acceptLegal: false });
  }

  function acceptedAnOldVersion(who: Credentials, version = "2000-01-01") {
    execFileSync("../deploy/scripts/e2e.sh", ["system", "legal-stale", who.email, version], {
      stdio: "inherit",
    });
  }

  test("un vendeur n'est jamais arrêté, même avec une ancienne version", async ({ page }) => {
    await signIn(page, seller);
    await expect(page.getByRole("heading", { level: 1, name: /^Bonjour / })).toBeVisible({
      timeout: 30_000,
    });
    acceptedAnOldVersion(seller);
    await page.goto("/sales");
    await expect(page.locator("#contenu")).toBeVisible({ timeout: 30_000 });
    await expect(page).toHaveURL(/\/sales$/);
  });

  test("premier login : « Avant de continuer », puis l'application", async ({ page }) => {
    await signIn(page);
    await expect(page).toHaveURL(/\/acceptation$/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: LEGAL_HEADING })).toBeVisible();
    // Première acceptation : rien à comparer.
    await expect(page.getByText(WHAT_CHANGED)).toHaveCount(0);

    // Rien d'autre n'est accessible : une page de l'application y ramène.
    await page.goto("/sales");
    await expect(page).toHaveURL(/\/acceptation$/, { timeout: 30_000 });

    const button = page.getByRole("button", { name: "Accepter et continuer" });
    await expect(button).toBeDisabled();
    await axe(page);

    // Les liens de la case s'ouvrent dans un nouvel onglet : la case cochée reste cochée.
    const box = page.getByRole("checkbox", { name: /J'ai lu et j'accepte/ });
    await box.check();
    for (const name of [/Lire les conditions/, /Lire la politique de confidentialité/]) {
      const [tab] = await Promise.all([
        page.context().waitForEvent("page"),
        page.getByRole("link", { name }).click(),
      ]);
      await tab.waitForLoadState();
      await expect(tab).toHaveURL(/\/(conditions|confidentialite)$/);
      expect(await tab.evaluate(() => window.opener)).toBeNull();
      await tab.close();
    }
    await expect(page).toHaveURL(/\/acceptation$/);
    await expect(box).toBeChecked();
    await box.uncheck();
    await page.emulateMedia({ colorScheme: "dark" });
    await axe(page);
    await page.emulateMedia({ colorScheme: "light" });

    await page.getByRole("checkbox", { name: /J'ai lu et j'accepte/ }).check();
    await expect(button).toBeEnabled();
    await button.click();
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: /^Bonjour / })).toBeVisible();
  });

  test("second login : plus d'écran d'acceptation", async ({ page }) => {
    await signIn(page);
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: /^Bonjour / })).toBeVisible();
    // Lot A (ADR 0130) : le menu du compte ne mène plus aux textes.
    await page.getByRole("button", { name: "Réglages et compte" }).click();
    await expect(page.getByRole("menuitem", { name: /Se déconnecter/ })).toBeVisible();
    await expect(page.getByRole("menuitem", { name: /Conditions|Confidentialité/ })).toHaveCount(0);
  });

  // CGU 1.2 (ADR 0165) : publiées sans nouvelle acceptation.
  test("un gérant qui a accepté la 1.1 n'est pas arrêté par la 1.2", async ({ page }) => {
    acceptedAnOldVersion(manager, "2026-12-27");
    await signIn(page);
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1, name: /^Bonjour / })).toBeVisible();
  });

  test("version à accepter de nouveau : l'écran revient et dit ce qui change", async ({ page }) => {
    acceptedAnOldVersion(manager);
    await signIn(page);
    await expect(page).toHaveURL(/\/acceptation$/, { timeout: 30_000 });
    await expect(page.getByText(WHAT_CHANGED)).toBeVisible();
    await page.getByRole("checkbox", { name: /J'ai lu et j'accepte/ }).check();
    await page.getByRole("button", { name: "Accepter et continuer" }).click();
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  });

  test("à 360 px, l'écran tient sans défilement de côté", async ({ page }) => {
    acceptedAnOldVersion(manager);
    await page.setViewportSize({ width: 360, height: 780 });
    await signIn(page);
    await expect(page).toHaveURL(/\/acceptation$/, { timeout: 30_000 });
    await expect(page.getByText(WHAT_CHANGED)).toBeVisible();
    await axe(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
