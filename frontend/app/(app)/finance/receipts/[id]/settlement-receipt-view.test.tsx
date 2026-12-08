import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { SettlementReceiptView } from "./settlement-receipt-view";

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { company: { receipt_format: "a4" } } }),
}));

const RECEIPT = {
  settlement_id: "st1",
  receipt_no: "RG-000012",
  received_at: "2026-12-07T10:30:00Z",
  cancelled: false,
  company: {
    name: "Boutique Keur Fatou",
    currency: "XOF",
    address: "Rue 10, Médina, Dakar",
    phone: "77 123 45 67",
    receipt_footer: null,
    logo_updated_at: null,
  },
  customer: { id: "c1", code: "CLI-0001", name: "Moussa Fall", phone: "77 000 00 00" },
  received_by: "Fatou",
  parts: [
    { method: "cash", amount: "5000.00", cancelled: false },
    { method: "wave", amount: "3000.00", cancelled: false },
  ],
  amount: "8000.00",
  lines: [
    {
      debt_id: "d1",
      sale_id: "s1",
      sale_no: "V-000042",
      invoice_date: "2026-11-20T09:00:00Z",
      principal: "10000.00",
      paid_before: "4000.00",
      paid_now: "6000.00",
      balance_after: "0.00",
    },
  ],
  balance_after: "3000.00",
};

let current: typeof RECEIPT = RECEIPT;

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(async () => current) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

describe("Reçu de règlement (ADR 0142)", () => {
  it("dit chaque facture, les moyens, le montant reçu et le reste dû", async () => {
    current = RECEIPT;
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    const inside = within(receipt);
    expect(inside.getByText("REÇU DE RÈGLEMENT")).toBeInTheDocument();
    expect(inside.getByText("Client : Moussa Fall")).toBeInTheDocument();
    expect(inside.getByText("Reçu par : Fatou")).toBeInTheDocument();
    expect(inside.getByText(/Facture n° 42 du 20\/11\/2026/)).toBeInTheDocument();
    expect(inside.getByText("Espèces")).toBeInTheDocument();
    expect(inside.getByText("Wave")).toBeInTheDocument();
    expect(inside.getByText(/^8\s000\sF$/)).toBeInTheDocument();
    expect(inside.getByText("RESTE DÛ").nextSibling).toHaveTextContent(/^3\s000\sF$/);
    expect(inside.queryByText("REÇU ANNULÉ")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Télécharger le PDF" })).toBeEnabled();
  });

  it("un encaissement annulé garde son reçu, marqué annulé", async () => {
    current = {
      ...RECEIPT,
      cancelled: true,
      parts: RECEIPT.parts.map((part) => ({ ...part, cancelled: true })),
    };
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    expect(within(receipt).getByText("REÇU ANNULÉ")).toBeInTheDocument();
    expect(within(receipt).getByText("Espèces (annulé)")).toBeInTheDocument();
  });
});
