import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { ProductsListView } from "./products-list-view";

/**
 * Filtres du stock (prompt 50, bloc F, ADR 0150) : les quatre états sur une ligne qui
 * défile, les catégories dans « Catégorie ▾ », les deux combinés dans l'adresse, l'ancien
 * `?filter=<catégorie>` toujours lu.
 */
const t = labels.stockScreens.list;
const f = labels.kit.categoryFilter;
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
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => true,
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/hooks/use-stock-places", () => ({
  useStockPlaces: () => ({
    store: null,
    reserve: null,
    hasReserve: false,
    canUseReserve: false,
    emptyOnly: false,
    leftInReserve: 0,
    loading: false,
  }),
}));

/** Vingt catégories : Boissons et sa sous-catégorie Jus, puis dix-huit autres. */
const CATEGORIES = [
  { id: "c-bois", name: "Boissons", parent_id: null },
  { id: "c-jus", name: "Jus", parent_id: "c-bois" },
  { id: "c-cafe", name: "Café et thé", parent_id: null },
  ...Array.from({ length: 17 }, (_, i) => ({
    id: `c-${i}`,
    name: `Rangée ${String(i + 1).padStart(2, "0")}`,
    parent_id: null,
  })),
];
vi.mock("@/lib/api/queries/categories", () => ({
  useCategories: () => ({ data: CATEGORIES }),
}));

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) =>
      path === "/api/v1/inventory/stock/summary"
        ? {
            product_count: 0,
            stock_value: null,
            incomplete_count: 0,
            low_count: 0,
            out_count: 0,
            to_move_count: 0,
            place_qty: null,
          }
        : { items: [], page: 1, page_size: 50, total: 0 },
    ),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

/** Les paramètres du dernier appel de la liste. */
function lastStockQuery(): Record<string, unknown> {
  const calls = (vi.mocked(api.GET).mock.calls as unknown as [string, unknown][]).filter(
    ([path]) => path === "/api/v1/inventory/stock",
  );
  const init = calls.at(-1)?.[1] as { params: { query: Record<string, unknown> } } | undefined;
  return init?.params.query ?? {};
}

beforeEach(() => {
  search = "";
  replace.mockClear();
  vi.mocked(api.GET).mockClear();
});

describe("Filtres du stock", { timeout: 15_000 }, () => {
  it("garde les quatre états sur une ligne, sans les catégories", async () => {
    renderWithClient(<ProductsListView />);
    const row = await screen.findByRole("group", { name: t.filters });
    expect(row).toHaveClass("flex-nowrap", "overflow-x-auto");
    expect(row.querySelectorAll("button")).toHaveLength(4);
    expect(screen.queryByRole("button", { name: "Boissons" })).toBeNull();
    expect(screen.getByRole("button", { name: f.button })).toBeInTheDocument();
  });

  it("ouvre la liste avec une recherche sans accent, sous-catégories sous leur parent", async () => {
    renderWithClient(<ProductsListView />);
    await userEvent.click(await screen.findByRole("button", { name: f.button }));
    const options = screen.getAllByRole("button", { pressed: false }).map((b) => b.textContent);
    expect(options.indexOf("Jus")).toBe(options.indexOf("Boissons") + 1);
    await userEvent.type(screen.getByRole("searchbox", { name: f.search }), "cafe");
    expect(screen.getByRole("button", { name: "Café et thé" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Boissons" })).toBeNull();
    await userEvent.clear(screen.getByRole("searchbox", { name: f.search }));
    await userEvent.type(screen.getByRole("searchbox", { name: f.search }), "zzz");
    expect(screen.getByText(f.none)).toBeInTheDocument();
  });

  it("combine « Épuisés » et « Boissons » dans l'adresse et la requête", async () => {
    search = "filter=out";
    renderWithClient(<ProductsListView />);
    await userEvent.click(await screen.findByRole("button", { name: f.button }));
    await userEvent.click(screen.getByRole("button", { name: "Boissons" }));
    expect(replace).toHaveBeenLastCalledWith(
      expect.stringMatching(/filter=out.*category=c-bois|category=c-bois.*filter=out/),
      { scroll: false },
    );
  });

  it("affiche « Catégorie : Boissons ✕ » et la croix l'enlève", async () => {
    search = "filter=out&category=c-bois";
    renderWithClient(<ProductsListView />);
    expect(await screen.findByText(f.chosen("Boissons"))).toBeInTheDocument();
    await vi.waitFor(() =>
      expect(lastStockQuery()).toMatchObject({ status: "out", category_id: "c-bois" }),
    );
    await userEvent.click(screen.getByRole("button", { name: f.clear("Boissons") }));
    expect(replace).toHaveBeenLastCalledWith("/products?filter=out", { scroll: false });
  });

  it("lit encore l'ancien lien ?filter=<catégorie>", async () => {
    search = "filter=c-jus";
    renderWithClient(<ProductsListView />);
    expect(await screen.findByText(f.chosen("Boissons › Jus"))).toBeInTheDocument();
    await vi.waitFor(() => expect(lastStockQuery()).toMatchObject({ category_id: "c-jus" }));
    expect(lastStockQuery().status).toBeUndefined();
    expect(screen.getByRole("button", { name: t.all })).toHaveAttribute("aria-pressed", "true");
  });

  it("« À surveiller » de l'accueil reste un état", async () => {
    search = "filter=watch";
    renderWithClient(<ProductsListView />);
    await vi.waitFor(() => expect(lastStockQuery()).toMatchObject({ status: "watch" }));
    expect(lastStockQuery().category_id).toBeUndefined();
  });
});
