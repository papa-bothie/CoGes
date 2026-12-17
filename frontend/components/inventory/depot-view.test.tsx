import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";
import type { ReserveState } from "@/lib/locations";
import { renderWithClient } from "@/test/render";

import { DepotView } from "./depot-view";

/** La page Dépôt (prompt 49, amendement du 17 décembre, point 7.3). */
const d = labels.depot;
const p = d.page;
const FROM = "from=%2Finventory%2Fdepot";
let search = "";
const replace = vi.fn((url: string) => {
  search = url.split("?")[1] ?? "";
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/inventory/depot",
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
let allowed = true;
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => allowed,
  Can: ({ children }: { children: React.ReactNode }) => (allowed ? <>{children}</> : null),
}));

const STORE = {
  id: "loc-s",
  name: "Magasin",
  kind: "store",
  is_active: true,
  created_at: "",
  product_count: 2,
} as const;
const RESERVE = {
  ...STORE,
  id: "loc-r",
  name: "Réserve",
  kind: "reserve",
  product_count: 1,
} as const;
let places: ReserveState & { loading: boolean };
vi.mock("@/hooks/use-stock-places", () => ({ useStockPlaces: () => places }));

const RICE = {
  product_id: "p-rice",
  sku: "ART-1",
  name: "Riz brisé 25 kg",
  description: null,
  unit: "sac",
  category_id: null,
  category_name: null,
  qty_on_hand: "38.000",
  avg_cost: null,
  stock_value: null,
  cost_pending: false,
  reorder_point: "10.000",
  status: "ok",
  last_movement_at: null,
  unit_price: "15500.00",
  level: "0.80",
  is_stock_tracked: true,
  photo: null,
  store_reorder_point: null,
  locations: [
    { location_id: "loc-s", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
    { location_id: "loc-r", kind: "reserve", name: "Réserve", qty_on_hand: "30.000" },
  ],
  to_move: false,
  place_qty: "30.000",
  place_status: "ok",
  place_level: "0.79",
};
let items: unknown[] = [RICE];

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) =>
      path === "/api/v1/inventory/stock/summary"
        ? {
            product_count: items.length,
            stock_value: items.length ? "420000.00" : "0.00",
            incomplete_count: 0,
            low_count: 0,
            out_count: 0,
            to_move_count: 0,
            place_qty: items.length ? "30.000" : "0.000",
          }
        : { items, page: 1, page_size: 50, total: items.length },
    ),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const base: ReserveState & { loading: boolean } = {
  store: STORE,
  reserve: RESERVE,
  hasReserve: true,
  canUseReserve: true,
  emptyOnly: false,
  leftInReserve: 0,
  loading: false,
};

beforeEach(() => {
  search = "";
  allowed = true;
  items = [RICE];
  places = { ...base };
  replace.mockClear();
  vi.mocked(api.GET).mockClear();
});

describe("La page Dépôt", () => {
  it("l'en-tête ambre, le retour au Stock et le résumé du dépôt", async () => {
    renderWithClient(<DepotView />);
    const title = screen.getByRole("heading", { level: 1, name: p.title });
    const header = title.closest("header")!;
    expect(header).toHaveClass("bg-depot");
    expect(within(header).getByRole("link", { name: labels.kit.nav.stock })).toHaveAttribute(
      "href",
      "/products",
    );
    expect(await within(header).findByText(/1 article · 30 unités/)).toBeInTheDocument();
    expect(header).toHaveTextContent(/Valeur 420\s000/);
  });

  it("seulement les articles du dépôt : le dépôt en grand, la boutique en petit et en vert", async () => {
    renderWithClient(<DepotView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    expect(within(row).getByText("Au dépôt : 30 sacs")).toHaveClass("text-depot-encre");
    expect(within(row).getByText("En boutique : 8")).toHaveClass("text-ventes-encre");
    // La même fiche que depuis Stock, qui ramène ici.
    expect(row).toHaveAttribute("href", `/products/p-rice?${FROM}`);
    expect(api.GET).toHaveBeenCalledWith(
      "/api/v1/inventory/stock",
      expect.objectContaining({
        params: { query: expect.objectContaining({ location: "reserve", sort: "qty" }) },
      }),
    );
  });

  it("les boutons : transférer en évidence, recevoir et corriger déjà réglés au dépôt", async () => {
    renderWithClient(<DepotView />);
    await screen.findByText("Riz brisé 25 kg");
    expect(screen.getByRole("link", { name: p.toStore })).toHaveAttribute(
      "href",
      `/inventory/transfer?${FROM}`,
    );
    expect(screen.getByRole("link", { name: p.receive })).toHaveAttribute(
      "href",
      `/inventory/receive?place=reserve&${FROM}`,
    );
    expect(screen.getByRole("link", { name: p.adjust })).toHaveAttribute(
      "href",
      `/inventory/adjust?place=reserve&${FROM}`,
    );
  });

  it("le tri par nom passe dans l'adresse", async () => {
    renderWithClient(<DepotView />);
    await screen.findByText("Riz brisé 25 kg");
    await userEvent.click(screen.getByRole("button", { name: p.sortName }));
    expect(replace).toHaveBeenLastCalledWith("/inventory/depot?sort=status", { scroll: false });
  });

  it("vide : « Le dépôt est vide » et « Recevoir au dépôt »", async () => {
    items = [];
    renderWithClient(<DepotView />);
    expect(await screen.findByText(p.empty)).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: p.receive });
    expect(links.at(-1)).toHaveAttribute("href", `/inventory/receive?place=reserve&${FROM}`);
    expect(screen.queryByRole("searchbox")).toBeNull();
  });

  it("après un transfert, le message de confirmation", async () => {
    search = "transfert=ok";
    renderWithClient(<DepotView />);
    expect(await screen.findByRole("status")).toHaveTextContent(p.done);
  });

  it("repassée sur Pro : le bandeau, et seulement « Transférer vers la boutique »", async () => {
    places = { ...base, canUseReserve: false, emptyOnly: true, leftInReserve: 1 };
    renderWithClient(<DepotView />);
    await screen.findByText("Riz brisé 25 kg");
    expect(screen.getByText(d.downgraded(1))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: p.toStore })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: p.receive })).toBeNull();
    expect(screen.queryByRole("link", { name: p.adjust })).toBeNull();
  });

  it("sans dépôt activé, le dit sans rien lire", () => {
    places = { ...base, reserve: null, hasReserve: false };
    renderWithClient(<DepotView />);
    expect(screen.getByText(p.noReserve)).toBeInTheDocument();
    expect(api.GET).not.toHaveBeenCalled();
  });
});
