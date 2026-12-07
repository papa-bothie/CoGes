import { describe, expect, it } from "vitest";

import { reminderMessage } from "./reminder";

const NBSP = /[  ]/g;

describe("Message de relance (ADR 0143)", () => {
  it("dit le total, chaque facture et son retard, comme le prompt", () => {
    const text = reminderMessage({
      customer: "Moussa Fall",
      shop: "Boutique Keur Fatou",
      total: "43000.00",
      currency: "XOF",
      invoices: [
        { sale_no: "V-000042", balance: "25000.00", overdue_days: 12 },
        { sale_no: "V-000057", balance: "18000.00", overdue_days: null },
      ],
    }).replace(NBSP, " ");
    expect(text).toBe(
      "Bonjour Moussa, il reste 43 000 F à régler chez Boutique Keur Fatou : " +
        "facture n° 42 (25 000 F, en retard de 12 jours) et facture n° 57 (18 000 F). Merci.",
    );
    expect(text).not.toMatch(/https?:|coges/i);
  });

  it("un jour de retard au singulier, trois factures avec des virgules, une dette notée", () => {
    const text = reminderMessage({
      customer: "Awa",
      shop: "Chez Awa",
      total: "6000.00",
      currency: "XOF",
      invoices: [
        { sale_no: "V-000001", balance: "1000.00", overdue_days: 1 },
        { sale_no: null, balance: "2000.00", overdue_days: null },
        { sale_no: "V-000003", balance: "3000.00", overdue_days: null },
      ],
    }).replace(NBSP, " ");
    expect(text).toContain("facture n° 1 (1 000 F, en retard de 1 jour), une dette (2 000 F) et");
  });

  it("sans facture détaillée, le total seul", () => {
    expect(
      reminderMessage({
        customer: "Awa",
        shop: "Chez Awa",
        total: "500.00",
        currency: "XOF",
        invoices: [],
      }).replace(NBSP, " "),
    ).toBe("Bonjour Awa, il reste 500 F à régler chez Chez Awa. Merci.");
  });
});
