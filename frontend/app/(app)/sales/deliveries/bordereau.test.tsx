import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DeliveryNoteButton } from "@/components/sales/delivery-note-button";
import { SaleDeliveryPill } from "@/components/sales/delivery-status";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { DeliveryDetailView } from "./[id]/delivery-detail-view";

const t = labels.deliveries;
let permissions: string[] = [];
let notes: { id: string; delivery_no: string; status: string }[] = [];
let hasRemaining = true;
let status = "to_deliver";
const patch = vi.fn();
const post = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/sales/deliveries/bl-1",
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { company: { name: "Keur Fatou" }, permissions } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: (rule: string) => permissions.includes(rule),
}));

function note() {
  return {
    id: "bl-1",
    delivery_no: "BL-000078",
    status,
    editable: status === "to_deliver" || status === "in_transit",
    sale: { id: "v-1", sale_no: "V-000123", quote_id: null },
    customer_name: "Awa Ndiaye",
    customer_phone: null,
    address: null,
    district: null,
    landmark: null,
    recipient_name: "Awa Ndiaye",
    recipient_phone: null,
    courier: null,
    delivered_at: null,
    note: null,
    reservations: status === "delivered" ? "Deux sacs déchirés" : null,
    show_prices: false,
    created_at: "2026-12-05T10:00:00Z",
    total: "0.00",
    lines: [
      {
        sale_item_id: "si-1",
        product_id: "p-1",
        name: "Ciment",
        description: null,
        unit: "sac",
        qty_ordered: "100.000",
        qty_delivered: "60.000",
        qty_remaining: "40.000",
        observation: "Sacs du haut",
        unit_price: "4500.00",
        amount: "270000.00",
      },
    ],
  };
}

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) => {
      if (path === "/api/v1/delivery-notes")
        return { items: notes, page: 1, page_size: 20, total: notes.length };
      if (path === "/api/v1/delivery-notes/remaining")
        return { sale_id: "v-1", lines: [], has_remaining: hasRemaining };
      return note();
    }),
    PATCH: (...args: unknown[]) => patch(...args),
    POST: (...args: unknown[]) => post(...args),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  permissions = ["deliveries:read", "deliveries:create", "deliveries:update"];
  notes = [];
  hasRemaining = true;
  status = "to_deliver";
  patch.mockReset();
  post.mockReset();
});

describe("état de livraison d'une vente", () => {
  it("se lit en mots, et rien sans bon", () => {
    const { rerender } = renderWithClient(<SaleDeliveryPill state="partial" />);
    expect(screen.getByText("Partiellement livrée")).toBeInTheDocument();
    rerender(<SaleDeliveryPill state={null} />);
    expect(screen.queryByText(/livrée/)).toBeNull();
  });
});

describe("bouton de la fiche de vente", () => {
  it("sans bon : « Bon de livraison »", async () => {
    renderWithClient(<DeliveryNoteButton saleId="v-1" className="" />);
    expect(await screen.findByRole("button", { name: t.fromSale })).toBeInTheDocument();
  });

  it("un bon et un reste : le bon, puis « Livrer le reste »", async () => {
    notes = [{ id: "bl-1", delivery_no: "BL-000078", status: "delivered" }];
    renderWithClient(<DeliveryNoteButton saleId="v-1" className="" />);
    expect(await screen.findByRole("button", { name: t.deliverRest })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t.openNote("78") })).toBeInTheDocument();
  });

  it("tout est livré : plus de bouton pour en créer", async () => {
    notes = [{ id: "bl-1", delivery_no: "BL-000078", status: "delivered" }];
    hasRemaining = false;
    renderWithClient(<DeliveryNoteButton saleId="v-1" className="" />);
    expect(await screen.findByRole("button", { name: t.openNote("78") })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: t.deliverRest })).toBeNull());
    expect(screen.queryByRole("button", { name: t.fromSale })).toBeNull();
  });
});

describe("lignes du bordereau", () => {
  it("montre les cinq colonnes et envoie la quantité saisie", async () => {
    patch.mockResolvedValue(note());
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    for (const column of Object.values(t.detail.columns).filter((c) => c !== "Montant"))
      expect(await screen.findByRole("columnheader", { name: column })).toBeInTheDocument();
    const qty = screen.getByRole("textbox", { name: t.detail.deliveredOf("Ciment") });
    expect(qty).toHaveValue("60");
    fireEvent.change(qty, { target: { value: "55,5" } });
    fireEvent.click(screen.getByRole("button", { name: t.detail.saveLines }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(patch.mock.calls[0]?.[1]).toMatchObject({
      body: {
        lines: [{ sale_item_id: "si-1", qty_delivered: "55.5", observation: "Sacs du haut" }],
      },
    });
  });

  it("refuse une quantité illisible sans appeler le serveur", async () => {
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    const qty = await screen.findByRole("textbox", { name: t.detail.deliveredOf("Ciment") });
    fireEvent.change(qty, { target: { value: "-3" } });
    fireEvent.click(screen.getByRole("button", { name: t.detail.saveLines }));
    expect(await screen.findByText(t.detail.badQty("Ciment"))).toBeInTheDocument();
    expect(patch).not.toHaveBeenCalled();
  });

  it("livré : quantités figées et réserves affichées", async () => {
    status = "delivered";
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    expect(await screen.findByText("Deux sacs déchirés")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: t.detail.deliveredOf("Ciment") })).toBeNull();
    expect(screen.queryByRole("button", { name: t.detail.saveLines })).toBeNull();
  });

  it("« Livré » demande les réserves, facultatives", async () => {
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    fireEvent.click(await screen.findByRole("button", { name: t.detail.deliver }));
    expect(screen.getByRole("textbox", { name: t.detail.reservations })).toBeInTheDocument();
  });
});
