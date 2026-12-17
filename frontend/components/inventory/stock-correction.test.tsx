import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { StockCorrection } from "./stock-correction";

const line = (id: string, name: string, unit: string, qty: string, status: string) => ({
  product_id: id,
  sku: id,
  name,
  unit,
  category_id: null,
  category_name: null,
  qty_on_hand: qty,
  avg_cost: "14000.0000",
  stock_value: "0.00",
  reorder_point: "3.000",
  status,
  last_movement_at: null,
  unit_price: "15500.00",
  level: "0.20",
  is_stock_tracked: true,
  locations: [
    { location_id: "loc-s", kind: "store", name: "Magasin", qty_on_hand: qty },
    { location_id: "loc-r", kind: "reserve", name: "Réserve", qty_on_hand: "10.000" },
  ],
});

const depot = vi.hoisted(() => ({ reserve: false }));
vi.mock("@/hooks/use-stock-places", () => ({
  useStockPlaces: () => ({
    store: {
      id: "loc-s",
      name: "Magasin",
      kind: "store",
      is_active: true,
      created_at: "",
      product_count: 0,
    },
    reserve: depot.reserve
      ? {
          id: "loc-r",
          name: "Réserve",
          kind: "reserve",
          is_active: true,
          created_at: "",
          product_count: 0,
        }
      : null,
    hasReserve: depot.reserve,
    canUseReserve: true,
    emptyOnly: false,
    leftInReserve: 0,
    loading: false,
  }),
}));

vi.mock("@/lib/api/client", () => ({
  api: {
    // Ordre du serveur : ruptures et seuils bas en tête.
    GET: vi.fn(async () => ({
      items: [
        line("riz", "Riz brisé 25 kg", "sac", "2.000", "low"),
        line("savon", "Savon Madar", "piece", "60.000", "ok"),
      ],
      page: 1,
      page_size: 100,
      total: 2,
    })),
    POST: vi.fn(async () => ({ id: "m1" })),
    PATCH: vi.fn(),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  depot.reserve = false;
});

describe("Corriger le stock", { timeout: 15_000 }, () => {
  it("met les articles bientôt épuisés en tête, avec leur quantité", async () => {
    renderWithClient(<StockCorrection />);
    const riz = await screen.findByRole("radio", { name: /Riz brisé 25 kg/ });
    expect(riz).toHaveTextContent("Plus que 2 sacs");
    expect(screen.getByRole("radio", { name: /Savon Madar/ })).toHaveTextContent("60 pièces");
  });

  it("corrige en moins avec une raison en tuile, sans rien écrire", async () => {
    renderWithClient(<StockCorrection />);
    // Le premier article, « Moins », 1 et « Abîmé ou cassé » sont choisis d'office.
    expect(await screen.findByRole("radio", { name: /Riz brisé 25 kg/ })).toBeChecked();
    expect(screen.getByText("2 sacs")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Moins" })).toBeChecked();
    expect(screen.getByRole("status")).toHaveTextContent("Après : 1 sac");
    expect(screen.getByRole("radio", { name: "Abîmé ou cassé" })).toBeChecked();

    await userEvent.click(screen.getByRole("button", { name: "Valider la correction" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/movements",
      expect.objectContaining({
        body: { product_id: "riz", reason_code: "damaged", qty_delta: "-1" },
      }),
    );
  });

  it("propose les raisons d'un ajout, et refuse de retirer plus qu'il n'y a", async () => {
    renderWithClient(<StockCorrection />);
    await screen.findByRole("radio", { name: /Riz brisé 25 kg/ });
    await userEvent.click(screen.getByRole("radio", { name: "Plus" }));
    expect(screen.getByRole("radio", { name: "Retrouvé" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Cadeau du fournisseur" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Périmé" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "Moins" }));
    const field = screen.getByLabelText("Quantité : Riz brisé 25 kg");
    await userEvent.clear(field);
    await userEvent.type(field, "5");
    expect(screen.getByText("Le logiciel n'en compte que 2 sacs")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Valider la correction" })).toBeDisabled();
  });
});

describe("Corriger le stock : le lieu (prompt 49, F2)", { timeout: 15_000 }, () => {
  it("« Corriger le dépôt » depuis la page Dépôt : « Au dépôt » déjà choisi (point 7.3)", async () => {
    depot.reserve = true;
    renderWithClient(<StockCorrection place="reserve" />);
    await screen.findByRole("radio", { name: /Riz brisé 25 kg/ });
    const group = screen.getByRole("group", { name: "Où se trouve la marchandise ?" });
    expect(within(group).getByRole("button", { name: /Au dépôt/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("avec une réserve, corrige le lieu choisi et compte dans ce lieu", async () => {
    depot.reserve = true;
    renderWithClient(<StockCorrection />);
    await screen.findByRole("radio", { name: /Riz brisé 25 kg/ });
    const group = screen.getByRole("group", { name: "Où se trouve la marchandise ?" });
    await userEvent.click(within(group).getByRole("button", { name: /Au dépôt/ }));
    expect(screen.getByRole("status")).toHaveTextContent("Après : 9 sacs");

    await userEvent.click(screen.getByRole("button", { name: "Valider la correction" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/movements",
      expect.objectContaining({
        body: {
          product_id: "riz",
          reason_code: "damaged",
          qty_delta: "-1",
          location_id: "loc-r",
        },
      }),
    );
  });

  it("les deux lieux ont leur icône et leur couleur (vert, ambre), pas l'orange du Stock", async () => {
    depot.reserve = true;
    renderWithClient(<StockCorrection />);
    await screen.findByRole("radio", { name: /Riz brisé 25 kg/ });
    const group = screen.getByRole("group", { name: "Où se trouve la marchandise ?" });
    const shop = within(group).getByRole("button", { name: /En boutique/ });
    const depotChip = within(group).getByRole("button", { name: /Au dépôt/ });
    expect(shop).toHaveAttribute("data-place", "store");
    expect(depotChip).toHaveAttribute("data-place", "reserve");
    for (const chip of [shop, depotChip]) {
      expect(chip.querySelector("svg")).not.toBeNull();
      expect(chip.className).not.toMatch(/bg-stock/);
    }
    expect(shop.className).toContain("bg-ventes-teinte");
    await userEvent.click(depotChip);
    expect(depotChip.className).toContain("bg-depot-teinte");
    expect(depotChip.className).toContain("border-depot");
  });
});
