import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";
import type { ReserveState } from "@/lib/locations";
import { renderWithClient } from "@/test/render";

import { ProductsListView } from "./products-list-view";

/**
 * L'écran Stock d'une boutique avec dépôt (prompt 49, amendement du 17 décembre, point 7) :
 * c'est la boutique (étiquette, quantité en boutique en grand, « + N au dépôt »), avec la
 * carte Dépôt ambre qui mène à sa page ; rien de tout cela pour une boutique Pro, qui ne
 * voit qu'une carte masquable (point 5).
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

const defaultGet = vi.mocked(api.GET).getMockImplementation()!;

beforeEach(() => {
  vi.mocked(api.GET).mockImplementation(defaultGet);
  search = "";
  manager = true;
  places = { ...base };
  replace.mockClear();
  vi.mocked(api.GET).mockClear();
  window.localStorage.clear();
});

const follows = (first: Element, second: Element) =>
  (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) ===
  Node.DOCUMENT_POSITION_FOLLOWING;

describe("Stock : l'écran est la boutique (point 7.1)", () => {
  it("l'étiquette « Boutique » à côté du titre, une seule ligne, aucun onglet", async () => {
    renderWithClient(<ProductsListView />);
    const title = screen.getByRole("heading", { level: 1 });
    expect(title.parentElement).toHaveTextContent(d.storeTag);
    expect(await screen.findByText("2 articles", { selector: "p" })).toBeInTheDocument();
    expect(screen.queryByRole("tablist")).toBeNull();
  });

  it("la quantité en boutique en grand, « + N au dépôt » en petit couleur dépôt", async () => {
    renderWithClient(<ProductsListView />);
    const rice = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    expect(within(rice).getByText("En boutique : 8 sacs")).toHaveClass("text-stock-encre");
    expect(within(rice).getByText("+ 30 au dépôt")).toHaveClass("text-depot-encre");
    const oil = screen.getByText("Huile 5 L").closest("a")!;
    expect(oil).toHaveTextContent("En boutique : 6 bouteilles");
    expect(oil).not.toHaveTextContent("au dépôt");
    // La liste est lue sur la boutique : tous les articles, état au seuil boutique.
    expect(api.GET).toHaveBeenCalledWith(
      "/api/v1/inventory/stock",
      expect.objectContaining({
        params: { query: expect.objectContaining({ location: "store" }) },
      }),
    );
  });

  it("« À sortir du dépôt » en tête, sous son titre, avec « Sortir du dépôt »", async () => {
    renderWithClient(<ProductsListView />);
    const heading = await screen.findByRole("heading", { name: d.toMoveGroup(1) });
    const group = screen.getByRole("list", { name: d.toMoveGroup(1) });
    expect(within(group).getByText("Riz brisé 25 kg")).toBeInTheDocument();
    expect(within(group).queryByText("Huile 5 L")).toBeNull();
    expect(follows(heading, screen.getByText("Huile 5 L"))).toBe(true);
    expect(screen.getByRole("link", { name: d.moveOutLabel("Riz brisé 25 kg") })).toHaveAttribute(
      "href",
      "/inventory/transfer?product=p-rice",
    );
    expect(screen.queryByRole("link", { name: d.moveOutLabel("Huile 5 L") })).toBeNull();
  });

  it("les grands raccourcis sont en haut, au-dessus de la liste", async () => {
    renderWithClient(<ProductsListView />);
    const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
    const receive = screen.getByRole("link", { name: /Recevoir une livraison/ });
    expect(follows(receive, row)).toBe(true);
    expect(screen.getByRole("link", { name: d.transferShortcut })).toBeInTheDocument();
  });
});

describe("Stock : la carte Dépôt (points 7.2 et 7.6)", () => {
  it("à droite de « Nouvel article » : les articles, la valeur et « 1 à sortir »", async () => {
    renderWithClient(<ProductsListView />);
    const card = await screen.findByRole("link", {
      name: /^Dépôt : 1 article, 420\s000\sF, 1 à sortir, ouvrir$/,
    });
    expect(card).toHaveAttribute("href", "/inventory/depot");
    expect(card).toHaveClass("bg-depot");
    expect(card.textContent).toMatch(/^Dépôt1 article ·420\s000\sF ·1 à sortir$/);
    // Un texte simple avec son icône, dans la couleur foncée du dépôt : pas de pastille.
    const toMove = within(card).getByText("1 à sortir");
    expect(toMove.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(toMove.className).not.toMatch(/\bbg-|rounded|text-stock/);
    expect(card).toHaveClass("text-sur-depot");
    const newArticle = screen.getByRole("link", { name: labels.stockScreens.list.newArticle });
    expect(card.parentElement).toBe(newArticle.parentElement);
    expect(follows(newArticle, card)).toBe(true);
    // Tout à droite, sur la ligne du titre ; sous 768 px, dessous et sur toute la largeur.
    expect(card.parentElement).toHaveClass("w-full", "md:w-auto");
    expect(card.parentElement!.parentElement).toHaveClass("flex-col", "md:justify-between");
    expect(follows(card, screen.getByRole("link", { name: /Recevoir une livraison/ }))).toBe(true);
  });

  it("sans valeur envoyée ni article à sortir, le nombre d'articles seul", async () => {
    vi.mocked(api.GET).mockImplementation((async (path: string) =>
      path === "/api/v1/inventory/stock/summary"
        ? {
            product_count: 2,
            stock_value: null,
            incomplete_count: 0,
            low_count: 0,
            out_count: 0,
            to_move_count: 0,
            place_qty: "30.000",
          }
        : { items: [], page: 1, page_size: 50, total: 0 }) as never);
    renderWithClient(<ProductsListView />);
    const card = await screen.findByRole("link", { name: "Dépôt : 2 articles, ouvrir" });
    expect(card.textContent).toBe("Dépôt2 articles");
  });

  it("sans valeur envoyée, « à sortir » reste après le nombre d'articles", async () => {
    vi.mocked(api.GET).mockImplementation((async (path: string) =>
      path === "/api/v1/inventory/stock/summary"
        ? {
            product_count: 7,
            stock_value: null,
            incomplete_count: 0,
            low_count: 0,
            out_count: 0,
            to_move_count: 3,
            place_qty: "30.000",
          }
        : { items: [], page: 1, page_size: 50, total: 0 }) as never);
    renderWithClient(<ProductsListView />);
    const card = await screen.findByRole("link", {
      name: "Dépôt : 7 articles, 3 à sortir, ouvrir",
    });
    expect(card.textContent).toBe("Dépôt7 articles ·3 à sortir");
  });

  it("Business sans dépôt activé : ni carte, ni étiquette ; la carte d'activation au gérant", async () => {
    places = { ...base, reserve: null, hasReserve: false };
    renderWithClient(<ProductsListView />);
    await screen.findByText("Riz brisé 25 kg");
    expect(screen.queryByRole("link", { name: /^Dépôt :/ })).toBeNull();
    expect(screen.queryByText(d.storeTag)).toBeNull();
    expect(screen.getByRole("heading", { name: d.activateCard.title })).toBeInTheDocument();
  });
});

describe("Stock d'une boutique Pro (point 5)", () => {
  beforeEach(() => {
    places = { ...base, reserve: null, hasReserve: false, canUseReserve: false };
  });

  it("ni carte Dépôt ni étiquette, seulement une carte discrète, masquable 30 jours", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const first = renderWithClient(<ProductsListView />);
      expect(screen.queryByRole("link", { name: /^Dépôt :/ })).toBeNull();
      expect(screen.queryByText(d.storeTag)).toBeNull();
      const card = await screen.findByRole("region", { name: d.proCard.title });
      expect(within(card).getByRole("link", { name: d.proCard.link })).toHaveAttribute(
        "href",
        "/settings/subscription",
      );
      const row = (await screen.findByText("Riz brisé 25 kg")).closest("a")!;
      expect(row).not.toHaveTextContent("En boutique");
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

describe("Stock : la valeur par lieu (prompt 53, ADR 0155)", () => {
  const summaryIs = (over: Record<string, unknown>) =>
    vi.mocked(api.GET).mockImplementation((async (path: string) =>
      path === "/api/v1/inventory/stock/summary"
        ? {
            product_count: 12,
            stock_value: "4650000.00",
            store_value: "1250000.00",
            reserve_value: "3400000.00",
            store_incomplete_count: 0,
            reserve_incomplete_count: 0,
            incomplete_count: 0,
            low_count: 0,
            out_count: 0,
            to_move_count: 0,
            place_qty: null,
            ...over,
          }
        : { items: [], page: 1, page_size: 50, total: 0 }) as never);

  const header = async () =>
    (await screen.findByRole("heading", { level: 1 })).parentElement!.parentElement!;

  it("une ligne : les articles et la valeur en boutique, en vert, sans total", async () => {
    summaryIs({});
    renderWithClient(<ProductsListView />);
    const value = await screen.findByText(/^1\s250\s000\sF$/);
    expect(value).toHaveClass("text-ventes-encre");
    expect(value.parentElement).toHaveTextContent(/^12 articles · 1\s250\s000\sF$/);
    const head = await header();
    expect(head).not.toHaveTextContent(/4\s650\s000|3\s400\s000|Au total|Valeur du stock/);
    // Aucun chiffre en rouge dans l'en-tête.
    expect(head.querySelector(".text-stock-encre, .text-depenses-encre")).toBeNull();
  });

  it("sans le droit de voir les coûts : « 12 articles », même si le total est envoyé", async () => {
    manager = false;
    summaryIs({ store_value: null, reserve_value: null, incomplete_count: 3 });
    renderWithClient(<ProductsListView />);
    expect(await screen.findByText("12 articles", { selector: "p" })).toBeInTheDocument();
    expect(await header()).not.toHaveTextContent(/\sF\b|sans prix/);
  });

  it("« 3 sans prix d'achat » : icône, lien vers « À compléter », détail par lieu", async () => {
    summaryIs({ incomplete_count: 3, store_incomplete_count: 1, reserve_incomplete_count: 2 });
    renderWithClient(<ProductsListView />);
    const link = await screen.findByRole("link", {
      name: "3 sans prix d'achat. Valeur incomplète : 3 articles sans prix d'achat, dont 2 au dépôt",
    });
    expect(link).toHaveAttribute("href", "/inventory/a-completer");
    expect(link).toHaveTextContent(/^3 sans prix d'achat$/);
    expect(link).toHaveClass("text-attention-encre");
    expect(link.querySelector("svg")).not.toBeNull();
    await userEvent.hover(link);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("dont 2 au dépôt");
  });

  it("les autres cas de la phrase, et l'accord des unités", () => {
    expect(d.noCost(1, 1, 0)).toBe("1 article sans prix d'achat, en boutique");
    expect(d.noCost(2, 0, 2)).toBe("2 articles sans prix d'achat, au dépôt");
    expect(d.noCost(1, 1, 1)).toBe("1 article sans prix d'achat, en boutique et au dépôt");
    expect(d.summary(1, "1")).toBe("1 article · 1 unité");
    expect(d.summary(3, "1 500")).toBe("3 articles · 1 500 unités");
  });

  it("sans dépôt, le même en-tête sans la carte", async () => {
    places = { ...base, reserve: null, hasReserve: false };
    summaryIs({ store_value: null, reserve_value: null, incomplete_count: 3 });
    renderWithClient(<ProductsListView />);
    const value = await screen.findByText(/^4\s650\s000\sF$/);
    expect(value).toHaveClass("text-ventes-encre");
    expect(value.parentElement).toHaveTextContent(/^12 articles · 4\s650\s000\sF$/);
    expect(screen.getByRole("link", { name: /^3 sans prix d'achat\. / })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Dépôt :/ })).toBeNull();
  });
});
