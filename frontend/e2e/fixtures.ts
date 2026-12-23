import { expect, type APIRequestContext, type Page } from "@playwright/test";

export type Credentials = { slug: string; email: string; password: string };

/** La boutique de démonstration : lue par les captures, l'audit axe et les écrans de pilotage. */
export const DEMO: Credentials = {
  slug: process.env.E2E_COMPANY_SLUG ?? "demo",
  email: process.env.E2E_EMAIL ?? "gerant@demo.example.com",
  password: process.env.E2E_PASSWORD ?? "demo-coges-2026",
};

/**
 * L'entreprise des parcours qui écrivent (ADR 0060) : articles, clients et vendeurs
 * « E2E » n'y côtoient jamais la démo. Créée vide par `make e2e-reset`.
 */
export const E2E: Credentials = {
  slug: process.env.E2E_WRITE_SLUG ?? "e2e",
  email: process.env.E2E_WRITE_EMAIL ?? "gerant@e2e.example.com",
  password: process.env.E2E_PASSWORD ?? "demo-coges-2026",
};

/**
 * `acceptLegal` (défaut) : si « Avant de continuer » s'ouvre (textes légaux, ADR 0117), la
 * case est cochée et l'écran passé, comme le ferait la personne. Le parcours qui prouve
 * l'écran lui-même passe `{ acceptLegal: false }`.
 */
export async function loginThroughUi(
  page: Page,
  credentials: Credentials,
  { acceptLegal = true }: { acceptLegal?: boolean } = {},
) {
  // Une fois chargé, le formulaire remet le dernier code de boutique puis place le curseur.
  // Remplir avant, c'est risquer d'ajouter au code remis au lieu de le remplacer (« e2ee2e »).
  await expect(page.locator("form input:focus")).toHaveCount(1);
  await page.getByLabel("Code de la boutique").fill(credentials.slug);
  await page.getByLabel("Votre e-mail ou téléphone").fill(credentials.email);
  await page.getByLabel("Mot de passe", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "Entrer" }).click();
  if (acceptLegal) await acceptLegalIfAsked(page);
}

export const LEGAL_HEADING = "Avant de continuer";

/**
 * Attend où mène la connexion : l'application (`#contenu`), une erreur, le mot de passe
 * provisoire, ou « Avant de continuer », qu'on accepte alors. Rien d'autre n'est touché.
 */
export async function acceptLegalIfAsked(page: Page) {
  const asked = page.getByRole("heading", { name: LEGAL_HEADING });
  const settled = asked
    .or(page.locator("#contenu"))
    // L'erreur du formulaire seulement : l'annonceur de route de Next est aussi un `alert`.
    .or(page.locator("form").getByRole("alert"))
    // Une saisie refusée avant tout appel : rien n'est envoyé, rien ne s'ouvrira.
    .or(page.locator('form [aria-invalid="true"]'))
    .or(page.getByRole("heading", { name: "Choisissez votre mot de passe" }));
  try {
    await settled.first().waitFor({ timeout: 30_000 });
  } catch {
    return;
  }
  if (!(await asked.isVisible())) return;
  await page.getByRole("checkbox", { name: /J'ai lu et j'accepte/ }).check();
  await page.getByRole("button", { name: "Accepter et continuer" }).click();
  await expect(page).not.toHaveURL(/\/acceptation$/, { timeout: 30_000 });
}

/**
 * Jeton d'accès d'un compte par l'API, textes légaux acceptés (ADR 0117) : sans cela, toute
 * route répond 409 `legal_acceptance_required`.
 */
export async function apiLogin(
  request: APIRequestContext,
  credentials: Credentials,
): Promise<string> {
  const response = await request.post("/api/v1/auth/login", {
    data: {
      company_slug: credentials.slug,
      email: credentials.email,
      password: credentials.password,
    },
  });
  expect(response.ok()).toBeTruthy();
  const token = (await response.json()).access_token as string;
  const accepted = await request.post("/api/v1/auth/legal-acceptance", {
    headers: { Authorization: `Bearer ${token}` },
    data: {},
  });
  expect(accepted.status()).toBe(204);
  return token;
}

/** Jeton d'un gérant, obtenu par l'API **à travers la réécriture du front**. */
export async function managerToken(
  request: APIRequestContext,
  company: Credentials = E2E,
): Promise<string> {
  return apiLogin(request, company);
}

/**
 * Vide les brouillons du gérant : « Nouvelle vente » reprend le brouillon du jour de la même
 * personne (ADR 0070), et chaque parcours doit partir d'un panier vide. Un brouillon ne se
 * supprime pas ; ses lignes, si.
 */
export async function emptyMyDrafts(request: APIRequestContext, company: Credentials = E2E) {
  const token = await managerToken(request, company);
  const headers = { Authorization: `Bearer ${token}` };
  const drafts = await request.get("/api/v1/sales?status=draft&mine=true&page_size=100", {
    headers,
  });
  for (const draft of (await drafts.json()).items as { id: string }[]) {
    const detail = await request.get(`/api/v1/sales/${draft.id}`, { headers });
    for (const item of (await detail.json()).items as { id: string }[]) {
      const removed = await request.delete(`/api/v1/sales/${draft.id}/items/${item.id}`, {
        headers,
      });
      expect(removed.ok()).toBeTruthy();
    }
  }
}

/** Crée un vendeur par les routes réelles et renvoie ses identifiants. */
export async function createSalesperson(request: APIRequestContext, company: Credentials = E2E) {
  return createAccount(request, "vendeur", company);
}

/** Crée un compte d'un rôle système (`vendeur`, `comptable`) par les routes réelles. */
export async function createAccount(
  request: APIRequestContext,
  roleName: "vendeur" | "comptable",
  company: Credentials = E2E,
): Promise<Credentials> {
  const token = await managerToken(request, company);
  const headers = { Authorization: `Bearer ${token}` };
  const roles = await (await request.get("/api/v1/roles?page_size=50", { headers })).json();
  const role = roles.items.find((item: { name: string }) => item.name === roleName);
  const email = `${roleName}-e2e-${Date.now()}@${company.slug}.example.com`;
  const password = `${roleName}-e2e-2026`;
  const created = await request.post("/api/v1/users", {
    headers,
    data: { email, full_name: `${roleName} E2E`, password, role_ids: [role.id] },
  });
  expect(created.status()).toBe(201);
  return { slug: company.slug, email, password };
}

/** Appels directs à l'API (à travers la réécriture du front), pour préparer un parcours. */
export async function managerApi(request: APIRequestContext, company: Credentials = E2E) {
  const token = await managerToken(request, company);
  const headers = { Authorization: `Bearer ${token}` };
  const write = () => ({ ...headers, "Idempotency-Key": crypto.randomUUID() });
  const call = async (
    method: "get" | "post" | "patch" | "put" | "delete",
    path: string,
    data?: unknown,
  ) => {
    const response = await request[method](`/api/v1${path}`, {
      headers: method === "get" ? headers : write(),
      data,
    });
    expect(response.ok(), `${method.toUpperCase()} ${path} → ${response.status()}`).toBeTruthy();
    return response.status() === 204 ? null : await response.json();
  };
  return {
    get: (path: string) => call("get", path),
    post: (path: string, data: unknown) => call("post", path, data),
    patch: (path: string, data: unknown) => call("patch", path, data),
    put: (path: string, data: unknown) => call("put", path, data),
    delete: (path: string) => call("delete", path),
  };
}

export type ManagerApi = Awaited<ReturnType<typeof managerApi>>;

/** Un article neuf au prix donné, sans taxe, avec `stock` unités au coût de 600. */
export async function stockedProduct(
  client: ManagerApi,
  {
    stock,
    price = "1000",
    name,
    description,
  }: { stock: string; price?: string; name?: string; description?: string },
) {
  const marker = crypto.randomUUID().slice(0, 8);
  const product = await client.post("/products", {
    sku: `E2E-${marker}`,
    name: name ?? `Article E2E ${marker}`,
    description,
    unit_price: price,
    default_tax_rate: "0",
    reorder_point: "1",
  });
  await client.post("/inventory/movements", {
    product_id: product.id,
    type: "initial",
    qty_delta: stock,
    unit_cost: "600",
  });
  return product as { id: string; name: string; sku: string };
}

export async function customerWithCredit(client: ManagerApi) {
  const marker = crypto.randomUUID().slice(0, 8);
  return (await client.post("/customers", {
    name: `Client E2E ${marker}`,
    credit_limit: "1000000",
  })) as { id: string; name: string };
}

/**
 * « Nouvelle vente » reprend le brouillon du jour (ADR 0070) : un parcours qui a besoin
 * d'un panier vide vide d'abord ses brouillons **par l'API**, puis attend le panier vide à
 * l'écran. Ni attente fixe ni course avec le chargement du brouillon (ADR 0150).
 */
export async function startWithEmptyCart(
  page: Page,
  request: APIRequestContext,
  path = "/sales/new",
) {
  await emptyMyDrafts(request);
  await page.goto(path);
  await expect(page.getByRole("searchbox", { name: "Chercher un article" })).toBeVisible();
  await expect(page.getByText("Touchez un article pour l'ajouter").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Vider le panier" })).toHaveCount(0);
}

/**
 * Choisit un type de dépense (prompt 51, bloc D, ADR 0151) : sa tuile s'il en a une, sinon
 * dans « Autre type ». L'entreprise e2e garde les types de tous les parcours : un type neuf
 * passe souvent par la liste.
 */
export async function pickExpenseType(page: Page, name: string) {
  // Les types arrivent après l'écran : une tuile au moins dit qu'ils sont là.
  await page.getByRole("radio").first().waitFor();
  const tile = page.getByRole("radio", { name, exact: true });
  if (await tile.isVisible()) {
    await tile.click();
    return;
  }
  await page.getByRole("button", { name: /^Autre type/ }).click();
  const search = page.getByRole("combobox", { name: /Chercher/ });
  if (await search.isVisible()) await search.fill(name);
  await page.getByRole("option", { name, exact: true }).click();
}

/** Le type choisi, en tuile ou dans « Autre type ». */
export function pickedExpenseType(page: Page, name: string) {
  return page
    .getByRole("radio", { name, exact: true, checked: true })
    .or(page.getByRole("button", { name: `Autre type : ${name}`, exact: true }));
}
