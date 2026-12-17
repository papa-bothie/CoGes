import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { ReserveState } from "@/lib/locations";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { TransferForm } from "./transfer-form";

const t = labels.depot.transfer;
const STORE = {
  id: "loc-s",
  name: "Magasin",
  kind: "store",
  is_active: true,
  created_at: "",
  product_count: 1,
} as const;
const RESERVE = {
  id: "loc-r",
  name: "Réserve",
  kind: "reserve",
  is_active: true,
  created_at: "",
  product_count: 1,
} as const;

let places: ReserveState & { loading: boolean };
let canTransfer = true;

vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { company: { id: "boutique" }, user: { id: "awa" } } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/inventory/transfer",
}));
vi.mock("@/hooks/use-stock-places", () => ({ useStockPlaces: () => places }));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => canTransfer }));

const riz = {
  product_id: "riz",
  sku: "riz",
  name: "Riz brisé 25 kg",
  unit: "sac",
  category_id: null,
  category_name: null,
  qty_on_hand: "38.000",
  avg_cost: null,
  stock_value: null,
  reorder_point: null,
  status: "ok",
  last_movement_at: null,
  unit_price: "15500.00",
  level: "0.50",
  is_stock_tracked: true,
  locations: [
    { location_id: "loc-s", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
    { location_id: "loc-r", kind: "reserve", name: "Réserve", qty_on_hand: "30.000" },
  ],
};

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) =>
      path === "/api/v1/inventory/transfers"
        ? { items: [], page: 1, page_size: 10, total: 0 }
        : { items: [riz], page: 1, page_size: 100, total: 1 },
    ),
    POST: vi.fn(async () => ({ id: "t1" })),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

function business(over: Partial<ReserveState> = {}) {
  places = {
    store: STORE,
    reserve: RESERVE,
    hasReserve: true,
    canUseReserve: true,
    emptyOnly: false,
    leftInReserve: 0,
    loading: false,
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  push.mockClear();
  canTransfer = true;
  business();
});

describe("Transférer (prompt 49, F2)", { timeout: 15_000 }, () => {
  it("montre avant de valider ce qui restera de chaque côté, puis envoie du dépôt vers la boutique", async () => {
    renderWithClient(<TransferForm productId="riz" />);
    const field = await screen.findByLabelText(t.qtyLabel("Riz brisé 25 kg"));
    expect(screen.getByText("Dépôt → Boutique")).toBeInTheDocument();
    const [fromTag, toTag] = document.querySelectorAll("[data-place]");
    expect(fromTag).toHaveAttribute("data-place", "reserve");
    expect(fromTag!.className).toContain("bg-depot-teinte");
    expect(fromTag!.querySelector("svg")).not.toBeNull();
    expect(toTag).toHaveAttribute("data-place", "store");
    expect(toTag!.className).toContain("bg-ventes-teinte");
    await userEvent.type(field, "5");
    expect(screen.getByText("Dépôt 30 → 25, Boutique 8 → 13")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: t.submit }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/transfers",
      expect.objectContaining({
        body: {
          from_location_id: "loc-r",
          to_location_id: "loc-s",
          lines: [{ product_id: "riz", qty: "5" }],
          note: null,
        },
        headers: expect.objectContaining({ "Idempotency-Key": expect.any(String) }),
      }),
    );
    expect(await screen.findByText(t.done)).toBeInTheDocument();
    // Ouvert depuis Stock : on reste ici.
    expect(push).not.toHaveBeenCalled();
  });

  it("ouvert depuis la page Dépôt, y revient avec le message (point 7.4)", async () => {
    renderWithClient(<TransferForm productId="riz" fromDepot />);
    await userEvent.type(await screen.findByLabelText(t.qtyLabel("Riz brisé 25 kg")), "5");
    await userEvent.click(screen.getByRole("button", { name: t.submit }));
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/inventory/depot?transfert=ok"));
  });

  it("refuse avant l'envoi plus que le départ n'en a, et le sens s'inverse", async () => {
    renderWithClient(<TransferForm productId="riz" />);
    const field = await screen.findByLabelText(t.qtyLabel("Riz brisé 25 kg"));
    await userEvent.click(screen.getByRole("button", { name: t.swap }));
    expect(screen.getByText("Boutique → Dépôt")).toBeInTheDocument();
    // Le sens se voit aussi aux couleurs des lieux : vert la boutique, ambre le dépôt.
    const tags = document.querySelectorAll("[data-place]");
    expect([...tags].map((tag) => tag.getAttribute("data-place"))).toEqual(["store", "reserve"]);
    await userEvent.type(field, "9");
    expect(screen.getByText(/Il n'en reste que 8 sacs en boutique/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t.submit })).toBeDisabled();
  });

  it("repassée sur Pro : seulement du dépôt vers la boutique, sans bouton pour inverser", async () => {
    business({ canUseReserve: false, emptyOnly: true, leftInReserve: 1 });
    renderWithClient(<TransferForm productId="riz" />);
    await screen.findByLabelText(t.qtyLabel("Riz brisé 25 kg"));
    expect(screen.getByText("Dépôt → Boutique")).toBeInTheDocument();
    expect(screen.getByText(t.emptyOnly)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t.swap })).toBeNull();
  });

  it("historique : un article par ligne, seule la quantité reste insécable", async () => {
    const line = (product_id: string, product_name: string, qty: string) => ({
      product_id,
      product_name,
      qty,
      unit: "sac",
    });
    vi.mocked(api.GET).mockImplementation((async (path: string) =>
      path === "/api/v1/inventory/transfers"
        ? {
            items: [
              {
                id: "t9",
                from_location_id: "loc-r",
                to_location_id: "loc-s",
                note: null,
                created_by: "awa",
                created_by_name: "Awa",
                created_at: "2026-12-16T10:00:00Z",
                lines: [
                  line("riz", "Riz brisé 25 kg", "4.000"),
                  line("sucre", "Sucre en poudre 50 kg", "6.000"),
                ],
              },
            ],
            page: 1,
            page_size: 10,
            total: 1,
          }
        : { items: [riz], page: 1, page_size: 100, total: 1 }) as never);
    renderWithClient(<TransferForm />);
    const history = await screen.findByRole("region", { name: t.history });
    const riceLine = await within(history).findByText(/Riz brisé 25 kg/);
    expect(riceLine.tagName).toBe("LI");
    expect(riceLine.className).not.toMatch(/numeric/);
    expect(within(riceLine).getByText("4 sacs")).toHaveClass("numeric");
    expect(within(history).getByText(/Sucre en poudre 50 kg/).tagName).toBe("LI");
  });

  it("sans réserve, dit d'abord de l'activer", async () => {
    business({ reserve: null, hasReserve: false });
    renderWithClient(<TransferForm />);
    expect(await screen.findByText(t.noReserve)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t.submit })).toBeNull();
  });
});
