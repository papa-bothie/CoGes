import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { SupplierPaymentSlipView } from "./supplier-payment-slip-view";

let search = "";
let settings: "ticket" | "a4" = "ticket";
const replace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/finance/payments/st1",
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { company: { receipt_format: settings } } }),
}));
vi.mock("@/lib/files", () => ({ saveBlob: vi.fn() }));
vi.mock("@/lib/pdf-share", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/pdf-share")>()),
  pdfFromResponse: vi.fn(async () => ({ blob: new Blob(["%PDF"]), filename: "Paiement.pdf" })),
}));

const SLIP = {
  settlement_id: "st1",
  payment_no: "PF-000003",
  paid_at: "2026-12-07T10:30:00Z",
  cancelled: false,
  company: {
    name: "Boutique Keur Fatou",
    currency: "XOF",
    address: "Rue 10, Médina, Dakar",
    phone: "77 123 45 67",
    receipt_footer: null,
    logo_updated_at: null,
  },
  supplier: { id: "f1", code: "FRN-0001", name: "Grossiste Diop", phone: null },
  paid_by: "Fatou",
  parts: [
    { method: "cash", amount: "5000.00", cancelled: false },
    { method: "wave", amount: "3000.00", cancelled: false },
  ],
  amount: "8000.00",
  lines: [
    {
      debt_id: "d1",
      delivered_at: "2026-11-20T09:00:00Z",
      product_names: ["Riz brisé", "Huile Niinal"],
      principal: "10000.00",
      paid_before: "2000.00",
      paid_now: "8000.00",
      balance_after: "0.00",
    },
  ],
  balance_after: "4000.00",
};

let current: typeof SLIP = SLIP;

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(async () => current) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  current = SLIP;
  search = "";
  settings = "ticket";
  replace.mockReset();
  vi.mocked(api.GET).mockClear();
});

describe("Pièce de paiement fournisseur (ADR 0144)", () => {
  it("dit chaque livraison, les moyens, le montant payé et le reste à payer", async () => {
    current = SLIP;
    renderWithClient(<SupplierPaymentSlipView settlementId="st1" />);
    const slip = await screen.findByRole("article", { name: "Paiement n° 3" });
    const inside = within(slip);
    expect(inside.getByText("PAIEMENT FOURNISSEUR")).toBeInTheDocument();
    expect(inside.getByText("Fournisseur : Grossiste Diop")).toBeInTheDocument();
    expect(inside.getByText("Payé par : Fatou")).toBeInTheDocument();
    expect(inside.getByText(/Livraison du 20\/11\/2026/)).toBeInTheDocument();
    expect(inside.getByText("Riz brisé, Huile Niinal")).toBeInTheDocument();
    expect(inside.queryByText(/Facture/)).not.toBeInTheDocument();
    expect(inside.getByText("MONTANT PAYÉ").nextSibling).toHaveTextContent(/^8\s000\sF$/);
    expect(inside.getByText("RESTE À PAYER").nextSibling).toHaveTextContent(/^4\s000\sF$/);
    expect(screen.getByRole("link", { name: /Retour à la fiche/ })).toHaveAttribute(
      "href",
      "/suppliers/f1",
    );
    // Document interne : aucun lien WhatsApp vers le fournisseur.
    expect(screen.queryByRole("link", { name: /WhatsApp/ })).not.toBeInTheDocument();
  });

  it("un paiement annulé garde sa pièce, marquée annulée", async () => {
    current = {
      ...SLIP,
      cancelled: true,
      parts: SLIP.parts.map((part) => ({ ...part, cancelled: true })),
    };
    renderWithClient(<SupplierPaymentSlipView settlementId="st1" />);
    const slip = await screen.findByRole("article", { name: "Paiement n° 3" });
    expect(within(slip).getByText("PAIEMENT ANNULÉ")).toBeInTheDocument();
    expect(within(slip).getByText("Espèces (annulé)")).toBeInTheDocument();
  });
});

describe("Pièce de paiement en A4 (correctif des blocs R et E)", () => {
  it("A4 des Réglages : livraisons réglées en tableau, moyens, total et reste", async () => {
    settings = "a4";
    renderWithClient(<SupplierPaymentSlipView settlementId="st1" />);
    const slip = await screen.findByRole("article", { name: "Paiement n° 3" });
    const inside = within(slip);
    expect(
      within(screen.getByRole("group", { name: "Format" })).getByRole("button", {
        name: "Format A4",
      }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(inside.getByText("PF-000003")).toBeInTheDocument();
    expect(inside.getByText("Payé à")).toBeInTheDocument();
    expect(inside.getByText("Grossiste Diop")).toBeInTheDocument();
    expect(inside.getAllByRole("columnheader")[0]).toHaveTextContent("Livraison");
    const line = inside.getByTestId("settlement-line");
    expect(within(line).getByText("Riz brisé, Huile Niinal")).toBeInTheDocument();
    expect(within(line).getByText("20/11/2026")).toBeInTheDocument();
    expect(inside.getByText("Montant payé").nextSibling).toHaveTextContent(/^8\s000\sF$/);
    expect(inside.getByText("Reste à payer après ce paiement").nextSibling).toHaveTextContent(
      /^4\s000\sF$/,
    );
    expect(inside.queryByText(/Facture/)).toBeNull();
  });

  it("?format=a4 : le PDF demandé est l'A4", async () => {
    search = "format=a4";
    renderWithClient(<SupplierPaymentSlipView settlementId="st1" />);
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Télécharger le PDF" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/settlements/{settlement_id}/payment-slip/pdf", {
        params: { path: { settlement_id: "st1" }, query: { format: "a4" } },
        parseAs: "blob",
      }),
    );
  });

  it("un paiement annulé est marqué « PAIEMENT ANNULÉ » sur la feuille A4", async () => {
    settings = "a4";
    current = { ...SLIP, cancelled: true };
    renderWithClient(<SupplierPaymentSlipView settlementId="st1" />);
    const slip = await screen.findByRole("article", { name: "Paiement n° 3" });
    expect(within(slip).getAllByText("PAIEMENT ANNULÉ")).toHaveLength(2);
  });
});
