import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { PeopleListView } from "./people-list-view";

const state = vi.hoisted(() => ({ money: true }));
const nav = vi.hoisted(() => ({ query: "", replace: vi.fn(), push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: nav.push }),
  usePathname: () => "/customers",
  useSearchParams: () => new URLSearchParams(nav.query),
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: undefined }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: (rule: string) => rule !== "debts:read" || state.money,
  Can: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async () => ({
      items: [
        {
          id: "moussa",
          name: "Moussa Fall",
          phone: "76 220 15 90",
          owed: state.money ? "25000.00" : null,
          owed_since: state.money ? new Date(Date.now() - 12 * 86_400_000).toISOString() : null,
          due_date: null,
          last_seen_at: new Date().toISOString(),
        },
        {
          id: "zeynab",
          name: "Zeynab Ka",
          phone: null,
          owed: state.money ? "0.00" : null,
          owed_since: null,
          due_date: null,
          last_seen_at: null,
        },
      ],
      page: 1,
      page_size: 50,
      total: 2,
      owing_count: state.money ? 1 : null,
      owed_total: state.money ? "25000.00" : null,
      customer_count: 2,
      supplier_count: 5,
    })),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  state.money = true;
  nav.query = "";
  nav.replace.mockClear();
});

describe("recherche gardée dans l'adresse", { timeout: 15_000 }, () => {
  it("un client touché juste après la frappe : l'écran ne ramène pas à la liste", async () => {
    // La recherche est déjà dans l'adresse ; on ouvre une fiche, l'adresse perd `search`
    // pendant que la liste est encore là : rien ne doit la remettre (constat du 19/12/2026).
    nav.query = "search=77+000+00";
    const view = renderWithClient(<PeopleListView kind="customer" />);
    await screen.findByRole("link", { name: /Moussa Fall/ });
    nav.query = "";
    view.rerender(<PeopleListView kind="customer" />);
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("taper une recherche l'écrit une fois dans l'adresse", async () => {
    const user = userEvent.setup();
    renderWithClient(<PeopleListView kind="customer" />);
    await user.type(await screen.findByRole("searchbox"), "Moussa");
    await vi.waitFor(() =>
      expect(nav.replace).toHaveBeenCalledWith("/customers?search=Moussa", { scroll: false }),
    );
    expect(nav.replace).toHaveBeenCalledTimes(1);
  });
});

describe("Clients et fournisseurs", { timeout: 15_000 }, () => {
  it("résume ce qui est dû et dit qui doit depuis quand", async () => {
    renderWithClient(<PeopleListView kind="customer" />);
    expect(await screen.findByText("1 client vous doit 25 000 F au total")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Clients (2)" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Fournisseurs (5)" })).toHaveAttribute(
      "href",
      "/suppliers",
    );
    const moussa = screen.getByRole("link", { name: /Moussa Fall/ });
    expect(moussa).toHaveTextContent(/Doit 25\s000\sF/);
    expect(moussa).toHaveTextContent("Depuis 12 jours");
    expect(screen.getByRole("link", { name: /Zeynab Ka/ })).toHaveTextContent("Aucun achat");
    expect(screen.getByRole("button", { name: "Qui me doivent" })).toBeInTheDocument();
  });

  it("ne montre aucun montant à un vendeur", async () => {
    state.money = false;
    renderWithClient(<PeopleListView kind="customer" />);
    expect(await screen.findByText("2 clients")).toBeInTheDocument();
    expect(screen.queryByText(/Doit/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Qui me doivent" })).not.toBeInTheDocument();
  });
});
