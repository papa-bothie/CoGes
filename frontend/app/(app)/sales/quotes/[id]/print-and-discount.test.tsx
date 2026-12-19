import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { DeliveryDetailView } from "../../deliveries/[id]/delivery-detail-view";
import { QuoteDetailView } from "./quote-detail-view";

const printPdf = vi.fn(async () => "printed");
vi.mock("@/lib/pdf-share", async (original) => ({
  ...(await original<typeof import("@/lib/pdf-share")>()),
  printPdf: (...args: unknown[]) => printPdf(...(args as [])),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/sales/quotes/q-1",
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { company: { name: "Keur Fatou" }, plan: { features: ["quotes"] } } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => true }));

const QUOTE = {
  id: "q-1",
  quote_no: "DEV-000012",
  status: "sent",
  customer_id: null,
  customer_name: "Awa Ndiaye",
  customer_phone: null,
  is_quick_customer: true,
  issued_on: "2026-12-01",
  valid_until: "2026-12-31",
  validity_days: 30,
  expires_in_days: 27,
  note: null,
  subtotal: "10300.00",
  discount_total: "100.00",
  global_discount: { amount: null, rate: "0.1000" },
  global_discount_total: "1020.00",
  tax_total: "0.00",
  total: "9180.00",
  line_count: 1,
  sale: null,
  sent_at: null,
  converted_at: null,
  created_at: "2026-12-01T10:00:00Z",
  editable: true,
  convertible: true,
  lines: [
    {
      id: "l-1",
      position: 1,
      product_id: "p-1",
      label: "Sac de riz",
      unit: "sac",
      qty: "2.000",
      unit_price: "5150.00",
      discount: "100.00",
      tax_rate: "0.0000",
      net_amount: "10200.00",
      tax_amount: "0.00",
      line_total: "10200.00",
    },
  ],
};

const NOTE = {
  id: "bl-1",
  delivery_no: "BL-000003",
  status: "to_deliver",
  sale: { id: "v-1", sale_no: "V-000123", quote_id: null },
  customer_name: "Awa Ndiaye",
  customer_phone: null,
  address: null,
  district: "Médina",
  landmark: null,
  recipient_name: null,
  recipient_phone: null,
  courier: null,
  delivered_at: null,
  note: null,
  show_prices: false,
  created_at: "2026-12-01T10:00:00Z",
  editable: true,
  lines: [],
  total: "0.00",
};

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) => {
      if (path.endsWith("/pdf"))
        return {
          data: new Blob(["%PDF"], { type: "application/pdf" }),
          response: new Response(null, { status: 200 }),
        };
      if (path.startsWith("/api/v1/quotes")) return QUOTE;
      if (path === "/api/v1/delivery-notes/{note_id}") return NOTE;
      return { items: [], page: 1, page_size: 100, total: 0 };
    }),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => printPdf.mockClear());

describe("devis : imprimer et remise globale", () => {
  it("« Imprimer » à côté de « Télécharger » ouvre l'impression du PDF", async () => {
    renderWithClient(<QuoteDetailView quoteId="q-1" />);
    const print = await screen.findByRole("button", { name: labels.quotes.detail.print });
    const download = screen.getByRole("button", { name: labels.quotes.detail.download });
    expect(download.nextElementSibling).toBe(print);
    fireEvent.click(print);
    await waitFor(() => expect(printPdf).toHaveBeenCalledOnce());
    expect(printPdf).toHaveBeenCalledWith(expect.objectContaining({ blob: expect.any(Blob) }), {
      title: "Devis n° 12",
    });
  });

  it("montre la remise globale et son pourcentage", async () => {
    renderWithClient(<QuoteDetailView quoteId="q-1" />);
    expect(await screen.findByText("Remise globale (10 %)")).toBeInTheDocument();
    expect(screen.getByText(/-1\s020\sF/)).toBeInTheDocument();
  });

  it("écrit l'unité de la ligne : « 2 sacs × 5 150 F » (prompt 50, ADR 0112)", async () => {
    renderWithClient(<QuoteDetailView quoteId="q-1" />);
    expect(await screen.findByText(/^2 sacs × 5\s150\sF$/)).toBeInTheDocument();
  });
});

describe("bon de livraison : imprimer et point de repère", () => {
  it("« Imprimer » à côté de « Télécharger » ouvre l'impression du PDF", async () => {
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    const print = await screen.findByRole("button", { name: labels.deliveries.detail.print });
    const download = screen.getByRole("button", { name: labels.deliveries.detail.download });
    expect(download.nextElementSibling).toBe(print);
    fireEvent.click(print);
    await waitFor(() => expect(printPdf).toHaveBeenCalledOnce());
  });

  it("« Point de repère » avec l'exemple grisé", async () => {
    renderWithClient(<DeliveryDetailView noteId="bl-1" />);
    const field = await screen.findByLabelText("Point de repère (facultatif)");
    expect(field).toHaveAttribute(
      "placeholder",
      "Ex. : en face de la mosquée, à côté de la pharmacie",
    );
    expect(field.className).toContain("placeholder:text-muted-foreground");
    expect(screen.queryByText(/^Repère/)).toBeNull();
  });
});
