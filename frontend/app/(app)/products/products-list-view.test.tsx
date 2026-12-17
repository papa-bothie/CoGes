import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";
import type { ReserveState } from "@/lib/locations";
import { renderWithClient } from "@/test/render";

import { ProductsListView } from "./products-list-view";

/**
 * L'écran Stock d'une boutique avec dépôt (prompt 49, amendement du 17 décembre, points 4
 * à 6) : de vrais onglets « Tout · En boutique · Au dépôt », la vue d'un lieu qui montre sa
 * quantité, et rien de tout cela pour une boutique Pro, qui ne voit qu'une carte masquable.
 */
const d = labels.depot;
let search = "";
const replace = vi.fn((url: string) => {
  search = url.split("?")[1] ?? "";
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/products",
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { plan: { features: [] } } }),
}));
let manager = true;
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => manager,
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/lib/api/queries/categories", () => ({ useCategories: () => ({ data: [] }) }));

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

const line = (over: Record<string, unknown>) => ({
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
  store_reorder_point: "10.000",
  locations: [
    { location_id: "loc-s", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
    { location_id: "loc-r", kind: "reserve", name: "Réserve", qty_on_hand: "30.000" },
  ],
  to_move: true,
  place_qty: null,
  place_status: null,
  place_level: null,
  ...over,
});

const RICE = line({});
const OIL = line({
  product_id: "p-oil",
  name: "Huile 5 L",
  unit: "bouteille",
  qty_on_hand: "6.000",
  to_move: false,
  locations: [
    { location_id: "loc-s", kind: "store", name: "Magasin", qty_on_hand: "6.000" },
    { location_id: "loc-r", kind: "reserve", name: "Réserve", qty_on_hand: "0.000" },
  ],
});

/** Ce que le serveur rend selon `?location=` : la vue du lieu ne garde que ses articles. */
function stockFor(location: string | undefined) {
  if (location === "reserve") {
    return [{ ...RICE, place_qty: "30.000", place_status: "ok", place_level: "0.63" }];
  }
  if (location === "store") {
    return [
      { ...RICE, place_qty: "8.000", place_status: "low", place_level: "0.17" },
      { ...OIL, place_qty: "6.000", place_status: "ok", place_level: "1.00" },
    ];
  }
  return [RICE, OIL];
}

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string, init?: { params?: { query?: Record<string, unknown> } }) => {
      const location = init?.params?.query?.location as string | undefined;
      if (path === "/api/v1/inventory/stock/summary") {
        return location === "reserve"
          ? {
              product_count: 1,
              stock_value: "420000.00",
              incomplete_count: 0,
              low_count: 0,
              out_count: 0,
              to_move_count: 1,
              place_qty: "30.000",
            }
          : {
              product_count: 2,
              stock_value: null,
              incomplete_count: 0,
              low_count: location ? 1 : 0,
              out_count: 0,
              to_move_count: 1,
              place_qty: location ? "14.000" : null,
            };
      }
      const items = stockFor(location);
      return { items, page: 1, page_size: 50, total: items.length };
    }),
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
  manager = true;
  places = { ...base };
  replace.mockClear();
  vi.mocked(api.GET).mockClear();
  window.localStorage.clear();
});

describe("Stock : les onglets du lieu (point 6)", () => {
  it("trois onglets au-dessus de la recherche, chacun nommé avec son nombre d'articles", async () => {
    renderWithClient(<ProductsListView />);
    const tablist = screen.getByRole("tablist", { name: d.tabs.label });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs).toHaveLength(3);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    // « À sortir du dépôt » en pastille sur « En boutique », une fois le résumé lu.
    expect(
      await within(tablist).findByRole("tab", {
        name: "En boutique, 2 articles, 1 à sortir du dépôt",
      }),
    ).toBeInTheDocument();
    expect(within(tablist).getByRole("tab", { name: "Au dépôt, 1 article" })).toBeInTheDocument();
    // La barre vient avant la recherche, et contrôle le panneau.
    const searchBox = screen.getByRole("searchbox");
    expect(tablist.compareDocumentPosition(searchBox) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", tabs[0]!.id);
  });

  it("les flèches changent d'onglet ; le choix va dans l'adresse et reste retenu", async () => {
    renderWithClient(<ProductsListView />);
    const [all] = screen.getAllByRole("tab");
    all!.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(replace).toHaveBeenLastCalledWith("/products?place=store", { scroll: false });
    expect(window.localStorage.getItem("coges:stock-place")).toBe("store");
    await userEvent.keyboard("{ArrowLeft}");
    expect(replace).toHaveBeenLastCalledWith("/products", { scroll: false });
  });

  it("à la visite suivante, l'onglet retenu revient", () => {
    window.localStorage.setItem("coges:stock-place", "reserve");
    renderWithClient(<ProductsListView />);
    expect(replace).toHaveBeenCalledWith("/products?place=reserve", { scroll: false });
  });

  it("la ligne sous le titre dit que c'est le total des deux lieux", async () => {
    renderWithClient(<ProductsListView />);
    expect(await screen.findByText(d.totalLine(2))).toBeInTheDocument();
  });

  it("« Tout » montre chaque lieu en pastille et le total", async () => {
    renderWithClient(<ProductsListView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    expect(row).toHaveTextContent("En boutique 8");
    expect(row).toHaveTextContent("Au dépôt 30");
    expect(row).toHaveTextContent("Total 38");
  });
});

describe("Stock : la vue d'un lieu (point 4)", () => {
  it("au dépôt : la quantité du lieu est le chiffre principal, le total en petit", async () => {
    search = "place=reserve";
    renderWithClient(<ProductsListView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    expect(row).toHaveTextContent("Au dépôt : 30 sacs");
    expect(row).toHaveTextContent("Total 38 sacs");
    // L'huile n'est pas au dépôt : elle n'est pas listée.
    expect(screen.queryByText("Huile 5 L")).toBeNull();
    // L'en-tête du lieu : nom, articles, quantité, valeur, et le transfert en évidence.
    const band = screen.getByRole("region", { name: d.inReserve });
    expect(band).toHaveTextContent("1 article · 30 unités");
    expect(band).toHaveTextContent(/Valeur 420\s000/);
    expect(within(band).getByRole("link", { name: d.band.toStore })).toHaveAttribute(
      "href",
      "/inventory/transfer",
    );
    // Au dépôt, pas de seuil : pas de puces d'état.
    expect(screen.queryByRole("button", { name: /Bientôt épuisés/ })).toBeNull();
  });

  it("en boutique : quantité du lieu, état au seuil boutique, « Sortir du dépôt »", async () => {
    search = "place=store";
    renderWithClient(<ProductsListView />);
    const rice = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    expect(rice).toHaveTextContent("En boutique : 8 sacs");
    expect(screen.getByText("En boutique : 8 sacs")).toHaveClass("text-stock-encre");
    const move = screen.getByRole("link", { name: d.moveOutLabel("Riz brisé 25 kg") });
    expect(move).toHaveAttribute("href", "/inventory/transfer?product=p-rice");
    // L'huile n'a rien à sortir du dépôt.
    expect(screen.queryByRole("link", { name: d.moveOutLabel("Huile 5 L") })).toBeNull();
    // Le vendeur ne voit pas la valeur : le serveur ne la donne pas.
    const band = screen.getByRole("region", { name: d.inStore });
    expect(band).toHaveTextContent("2 articles · 14 unités");
    expect(band).not.toHaveTextContent("Valeur");
  });
});

describe("Stock : en boutique, « À sortir du dépôt » en tête ; raccourcis sous la liste", () => {
  it("le groupe a son titre et son nombre, avant les autres articles", async () => {
    search = "place=store";
    renderWithClient(<ProductsListView />);
    const heading = await screen.findByRole("heading", { name: d.toMoveGroup(1) });
    const group = screen.getByRole("list", { name: d.toMoveGroup(1) });
    expect(within(group).getByText("Riz brisé 25 kg")).toBeInTheDocument();
    expect(within(group).queryByText("Huile 5 L")).toBeNull();
    const oil = screen.getByText("Huile 5 L");
    expect(heading.compareDocumentPosition(oil) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("dans la vue d'un lieu, la liste vient sous le bandeau et les raccourcis après elle", async () => {
    search = "place=reserve";
    renderWithClient(<ProductsListView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    const shortcuts = screen.getByRole("navigation", { name: d.shortcuts });
    expect(row.compareDocumentPosition(shortcuts) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(within(shortcuts).getByRole("link", { name: /Recevoir une livraison/ })).toBeVisible();
  });

  it("« Tout » garde les grands raccourcis au-dessus de la liste", async () => {
    renderWithClient(<ProductsListView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    const receive = screen.getByRole("link", { name: /Recevoir une livraison/ });
    expect(receive.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(screen.queryByRole("navigation", { name: d.shortcuts })).toBeNull();
  });
});

describe("Stock d'une boutique Pro (point 5)", () => {
  beforeEach(() => {
    places = { ...base, reserve: null, hasReserve: false, canUseReserve: false };
  });

  it("ni onglets ni pastilles, seulement une carte discrète, masquable 30 jours", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const first = renderWithClient(<ProductsListView />);
      expect(screen.queryByRole("tablist")).toBeNull();
      const card = await screen.findByRole("region", { name: d.proCard.title });
      expect(within(card).getByRole("link", { name: d.proCard.link })).toHaveAttribute(
        "href",
        "/settings/subscription",
      );
      const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
      expect(row).not.toHaveTextContent("En boutique");
      // Sans dépôt, la ligne sous le titre reste comme avant.
      expect(screen.queryByText(/Au total \(boutique/)).toBeNull();
      await userEvent.click(within(card).getByRole("button", { name: d.proCard.dismiss }));
      expect(screen.queryByRole("region", { name: d.proCard.title })).toBeNull();
      first.unmount();

      // 29 jours plus tard, toujours masquée ; après 30, elle revient.
      vi.setSystemTime(new Date(Date.now() + 29 * 86_400_000));
      const second = renderWithClient(<ProductsListView />);
      await act(async () => {});
      expect(screen.queryByRole("region", { name: d.proCard.title })).toBeNull();
      second.unmount();
      vi.setSystemTime(new Date(Date.now() + 2 * 86_400_000));
      renderWithClient(<ProductsListView />);
      expect(await screen.findByRole("region", { name: d.proCard.title })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("le vendeur d'une boutique Pro ne voit pas la carte", async () => {
    manager = false;
    renderWithClient(<ProductsListView />);
    await screen.findByText("Riz brisé 25 kg");
    expect(screen.queryByRole("region", { name: d.proCard.title })).toBeNull();
  });

  it("repassée sur Pro : le bandeau dit ce qui reste au dépôt", async () => {
    places = { ...base, canUseReserve: false, emptyOnly: true, leftInReserve: 3 };
    renderWithClient(<ProductsListView />);
    expect(screen.getByText(d.downgraded(3))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: d.downgradedAction })).toHaveAttribute(
      "href",
      "/inventory/transfer",
    );
  });
});
