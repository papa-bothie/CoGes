import { describe, expect, it } from "vitest";

import { multiplyDecimal } from "./decimal";
import { stockRecount } from "./purchase-price";

const line = {
  qty_on_hand: "38.000",
  avg_cost: "500.0000",
  stock_value: "19000.00",
  cost_pending: false,
};

describe("multiplyDecimal", () => {
  it("multiplie sans virgule flottante", () => {
    expect(multiplyDecimal("38.000", "600")).toBe("22800.000");
    expect(multiplyDecimal("0.1", "0.2")).toBe("0.02");
    expect(multiplyDecimal("-2", "3")).toBe("-6");
    expect(multiplyDecimal("x", "3")).toBeNull();
  });
});

describe("le stock recompté au nouveau prix d'achat (ADR 0156)", () => {
  it("annonce le coût et la valeur avant et après", () => {
    expect(stockRecount(line, "500.0000", "600")).toEqual({
      qty: "38.000",
      from: "500.0000",
      to: "600",
      valueFrom: "19000.00",
      valueTo: "22800.000",
    });
  });

  it("n'annonce rien quand rien ne sera recompté", () => {
    expect(stockRecount(undefined, "500", "600")).toBeNull();
    expect(stockRecount({ ...line, qty_on_hand: "0" }, "500", "600")).toBeNull();
    expect(stockRecount({ ...line, cost_pending: true }, null, "600")).toBeNull();
    expect(stockRecount(line, "500", null)).toBeNull();
    // Prix d'achat inchangé, même si le stock est compté autrement.
    expect(stockRecount(line, "600.0000", "600")).toBeNull();
    // Nouveau prix d'achat égal au coût moyen : la fiche seule change.
    expect(stockRecount(line, "450", "500")).toBeNull();
  });

  it("recompte un prix changé plus tôt quand on le demande", () => {
    expect(stockRecount(line, "600.0000", "600.0000", true)?.valueTo).toBe("22800.0000000");
  });
});
