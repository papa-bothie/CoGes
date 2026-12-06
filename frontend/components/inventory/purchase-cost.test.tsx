import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { CostPendingView, PurchaseCostForm } from "./purchase-cost";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: undefined }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async () => ({
      items: [
        {
          product_id: "savon",
          name: "Savon",
          description: null,
          unit: "piece",
          qty_on_hand: "6.000",
          cost_pending: true,
          unknown_sale_lines: 2,
          since: "2026-12-01T10:00:00Z",
        },
      ],
      page: 1,
      page_size: 50,
      total: 1,
    })),
    POST: vi.fn(async () => ({})),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => vi.mocked(api.POST).mockClear());

describe("Renseigner le prix d'achat (ADR 0138)", () => {
  it("n'envoie rien tant que le prix est vide, puis l'envoie tel quel", async () => {
    renderWithClient(<PurchaseCostForm productId="savon" name="Savon" />);
    const save = screen.getByRole("button", { name: "Enregistrer le prix d'achat" });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Prix d'achat (F)"), "350");
    await userEvent.click(save);
    expect(api.POST).toHaveBeenCalledWith("/api/v1/inventory/products/{product_id}/purchase-cost", {
      params: { path: { product_id: "savon" } },
      body: { cost_price: "350" },
    });
  });

  it("liste les articles à compléter, avec leurs ventes hors du bénéfice", async () => {
    renderWithClient(<CostPendingView />);
    expect(await screen.findByRole("link", { name: "Savon" })).toHaveAttribute(
      "href",
      "/products/savon",
    );
    expect(screen.getByText(/2 ventes hors du bénéfice/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Renseigner le prix d'achat" }));
    expect(screen.getByLabelText("Prix d'achat (F)")).toBeInTheDocument();
  });
});
