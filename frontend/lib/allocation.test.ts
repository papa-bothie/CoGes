import { describe, expect, it } from "vitest";

import { settlementPlan, splitAcrossDebts } from "./allocation";

const DEBTS = [
  { id: "a", balance: "10000.00" },
  { id: "b", balance: "5000.00" },
  { id: "c", balance: "2500.00" },
];

describe("préremplissage d'un règlement réparti", () => {
  it("solde les dettes dans l'ordre, puis s'arrête", () => {
    expect(splitAcrossDebts("12000", DEBTS)).toEqual({ a: "10000.00", b: "2000.00" });
  });

  it("couvre tout sans jamais dépasser un solde", () => {
    expect(splitAcrossDebts("30000", DEBTS)).toEqual({
      a: "10000.00",
      b: "5000.00",
      c: "2500.00",
    });
  });

  it("n'affecte rien d'un montant nul ou illisible", () => {
    expect(splitAcrossDebts("0", DEBTS)).toEqual({});
    expect(splitAcrossDebts("abc", DEBTS)).toEqual({});
  });
});

const INVOICES = [
  { id: "late", balance: "25000.00", label: "Facture n° 42" },
  { id: "old", balance: "10000.00", label: "Facture n° 45" },
  { id: "new", balance: "18000.00", label: "Facture n° 57" },
];

describe("règlement facture par facture (ADR 0140)", () => {
  it("toutes cochées : le montant se répartit dans l'ordre affiché", () => {
    const plan = settlementPlan({
      invoices: INVOICES,
      checked: ["late", "old", "new"],
      amount: "30000",
      adjusted: null,
    });
    expect(plan.checkedTotal).toBe(53000n);
    expect(plan.ok).toBe(true);
    expect(plan.shares).toEqual({ late: 25000n, old: 5000n });
  });

  it("une facture sur deux : seules les cochées reçoivent", () => {
    const plan = settlementPlan({
      invoices: INVOICES,
      checked: ["old", "new"],
      amount: "20000",
      adjusted: null,
    });
    expect(plan.checkedTotal).toBe(28000n);
    expect(plan.shares).toEqual({ old: 10000n, new: 10000n });
    expect(plan.shares.late).toBeUndefined();
  });

  it("refuse le trop-perçu au-delà des factures cochées", () => {
    const plan = settlementPlan({
      invoices: INVOICES,
      checked: ["new"],
      amount: "20000",
      adjusted: null,
    });
    expect(plan.ok).toBe(false);
    expect(plan.error).toBe("too_much");
  });

  it("refuse un montant vide et l'absence de facture cochée", () => {
    expect(
      settlementPlan({ invoices: INVOICES, checked: ["new"], amount: "", adjusted: null }).error,
    ).toBe("empty");
    expect(
      settlementPlan({ invoices: INVOICES, checked: [], amount: "1000", adjusted: null }).error,
    ).toBe("none_checked");
  });

  it("ajusté ligne par ligne : la somme doit faire le montant reçu", () => {
    const good = settlementPlan({
      invoices: INVOICES,
      checked: ["late", "new"],
      amount: "15000",
      adjusted: { late: "5000", new: "10000" },
    });
    expect(good.ok).toBe(true);
    expect(good.shares).toEqual({ late: 5000n, new: 10000n });

    const wrong = settlementPlan({
      invoices: INVOICES,
      checked: ["late", "new"],
      amount: "15000",
      adjusted: { late: "5000", new: "9000" },
    });
    expect(wrong.ok).toBe(false);
    expect(wrong.error).toBe("sum_mismatch");
    expect(wrong.adjustedTotal).toBe(14000n);
  });

  it("ajusté : une ligne au-delà de son reste est refusée, une ligne décochée ne compte pas", () => {
    const over = settlementPlan({
      invoices: INVOICES,
      checked: ["old"],
      amount: "12000",
      adjusted: { old: "12000" },
    });
    expect(over.ok).toBe(false);
    expect(over.error).toBe("line_too_much");
    expect(over.badLine).toBe("old");

    const unchecked = settlementPlan({
      invoices: INVOICES,
      checked: ["old"],
      amount: "10000",
      adjusted: { old: "10000", new: "5000" },
    });
    expect(unchecked.ok).toBe(true);
    expect(unchecked.shares).toEqual({ old: 10000n });
  });
});
