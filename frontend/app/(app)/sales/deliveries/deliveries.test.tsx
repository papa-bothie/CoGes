import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SalesTabs } from "@/components/sales/sales-tabs";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { DeliveriesListView, DELIVERY_FILTERS } from "./deliveries-list-view";

let permissions: string[] = [];
let features: string[] = [];

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/sales/deliveries",
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { plan: { features }, permissions } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: (rule: string) => permissions.includes(rule),
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async () => ({
      items: [
        {
          id: "bl-1",
          delivery_no: "BL-000078",
          status: "to_deliver",
          sale: { id: "v-1", sale_no: "V-000123", quote_id: null },
          customer_name: "Awa Ndiaye",
          recipient_name: "Awa Ndiaye",
          district: "Médina",
        },
      ],
      page: 1,
      page_size: 100,
      total: 1,
    })),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

describe("barre de la rubrique Vendre", () => {
  it("montre les trois onglets, et le cadenas des devis sur Pro", () => {
    permissions = ["sales:read", "quotes:read", "deliveries:read"];
    features = ["sales", "documents"];
    renderWithClient(<SalesTabs current="deliveries" />);
    expect(screen.getByRole("link", { name: labels.quotes.tabs.sales })).toHaveAttribute(
      "href",
      "/sales",
    );
    expect(screen.getByRole("link", { name: /Devis/ })).toHaveAttribute("href", "/sales/quotes");
    expect(screen.getByLabelText(labels.settingsScreens.locked.badge)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: labels.quotes.tabs.deliveries })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("ne montre que les écrans permis : un seul onglet, pas de barre", () => {
    permissions = ["sales:read"];
    renderWithClient(<SalesTabs current="sales" />);
    expect(screen.queryByRole("navigation")).toBeNull();
  });
});

describe("liste des livraisons", () => {
  it("chaque statut a sa puce, « à livrer » se lance en un geste", async () => {
    permissions = ["sales:read", "deliveries:read", "deliveries:update"];
    renderWithClient(<DeliveriesListView />);
    expect(await screen.findByText("Bon n° 78 · vente n° 123")).toBeInTheDocument();
    // Le filtre est une liste fermée (ADR 0151) : seul le badge du bon dit « à livrer ».
    expect(screen.getAllByText(labels.deliveries.status.to_deliver)).toHaveLength(1);
    expect(screen.getByRole("button", { name: labels.deliveries.filters.label })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(
      screen.getByRole("button", { name: labels.deliveries.detail.start }),
    ).toBeInTheDocument();
    expect(DELIVERY_FILTERS).toEqual(["all", "to_deliver", "in_transit", "delivered", "cancelled"]);
  });

  it("sans le droit de modifier : pas de bouton", async () => {
    permissions = ["deliveries:read"];
    renderWithClient(<DeliveriesListView />);
    await screen.findByText("Bon n° 78 · vente n° 123");
    expect(screen.queryByRole("button", { name: labels.deliveries.detail.start })).toBeNull();
  });
});
