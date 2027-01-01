import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CompanyPage, CompanySummary } from "@/lib/api/schema";

import { CompanyList } from "./company-list";

const navigation = vi.hoisted(() => ({ params: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/companies",
  useSearchParams: () => navigation.params,
}));

const SHOP: CompanySummary = {
  id: "c1",
  name: "Boutique Awa",
  slug: "boutique-awa",
  status: "active",
  created_at: "2026-10-01T10:00:00Z",
  user_count: 2,
  last_activity_at: null,
  plan_name: "Pro",
  active_products: 1312,
  max_products: 500,
  photo_count: 7,
  last_sale_at: "2026-11-12T10:00:00Z",
  days_since_last_sale: 50,
};
const PAGE: CompanyPage = {
  items: [
    SHOP,
    { ...SHOP, id: "c2", name: "Hier", max_products: null, days_since_last_sale: 1 },
    { ...SHOP, id: "c3", name: "Du jour", days_since_last_sale: 0 },
    { ...SHOP, id: "c4", name: "Neuve", last_sale_at: null, days_since_last_sale: null },
  ],
  page: 1,
  page_size: 20,
  total: 4,
};

const GET = vi.fn(async (..._args: unknown[]) => ({
  data: PAGE,
  response: new Response(null, { status: 200 }),
}));

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  api: { GET: (...args: unknown[]) => GET(...args) },
}));

const row = async (name: string) =>
  within(await screen.findByRole("table")).getByRole("row", { name: new RegExp(name) });

beforeEach(() => {
  navigation.params = new URLSearchParams();
  GET.mockClear();
});

describe("liste des entreprises", () => {
  it("date la dernière vente et dit son ancienneté", async () => {
    render(<CompanyList />);
    expect(await row("Boutique Awa")).toHaveTextContent("12/11/2026 (il y a 50 jours)");
    expect(await row("Hier")).toHaveTextContent("(il y a 1 jour)");
    expect(await row("Du jour")).toHaveTextContent("(aujourd'hui)");
    expect(await row("Neuve")).toHaveTextContent("jamais");
  });

  it("montre les articles sur la limite, ou seuls quand il n'y en a pas", async () => {
    render(<CompanyList />);
    expect(await row("Boutique Awa")).toHaveTextContent(/1\s312 sur 500/);
    expect(await row("Hier")).not.toHaveTextContent("sur 500");
  });

  it("n'affiche aucun nombre de ventes", async () => {
    render(<CompanyList />);
    const headers = within(await screen.findByRole("table")).getAllByRole("columnheader");
    expect(headers.map((header) => header.textContent)).toEqual([
      "Entreprise",
      "Statut",
      "Inscription",
      "Comptes",
      "Articles",
      "Photos",
      "Dernière vente",
      "Dernière activité",
    ]);
  });

  it("garde le tri dans l'adresse, avec les filtres, et revient à la page 1", async () => {
    navigation.params = new URLSearchParams("status=active&sort=last_sale&page=3");
    render(<CompanyList />);
    await screen.findByRole("table");
    expect(GET).toHaveBeenCalledWith(
      "/api/v1/platform/companies",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({ sort: "last_sale", status: "active", page: 3 }),
        },
      }),
    );
    expect(screen.getByText("Les boutiques les plus inactives en premier.")).toBeVisible();
    const sorts = within(screen.getByRole("group", { name: "Trier par" }));
    expect(sorts.getByRole("link", { name: "Dernière vente" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    expect(sorts.getByRole("link", { name: "Nombre d'articles" })).toHaveAttribute(
      "href",
      "/companies?status=active&sort=products",
    );
  });

  it("ignore un tri inconnu dans l'adresse", async () => {
    navigation.params = new URLSearchParams("sort=ventes");
    render(<CompanyList />);
    await screen.findByRole("table");
    expect(GET).toHaveBeenCalledWith(
      "/api/v1/platform/companies",
      expect.objectContaining({
        params: { query: expect.objectContaining({ sort: undefined }) },
      }),
    );
  });
});
