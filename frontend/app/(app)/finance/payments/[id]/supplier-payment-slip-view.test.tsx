import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { SupplierPaymentSlipView } from "./supplier-payment-slip-view";

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { company: { receipt_format: "a4" } } }),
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
