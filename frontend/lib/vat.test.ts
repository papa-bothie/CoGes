import { describe, expect, it } from "vitest";

import { taxModeOf, vatLabel, vatRecap } from "./vat";

describe("taxModeOf", () => {
  it("lit le mode, sinon l'ancien interrupteur (absent = pour tous)", () => {
    expect(taxModeOf({ tax_mode: "business" })).toBe("business");
    expect(taxModeOf({ tax_enabled: false })).toBe("none");
    expect(taxModeOf({})).toBe("all");
    expect(taxModeOf({ tax_mode: "autre", tax_enabled: true })).toBe("all");
  });
});

describe("vatRecap", () => {
  it("10 000 HT, 1 800 de TVA, 11 800 TTC", () => {
    expect(
      vatRecap({
        with_vat: true,
        total: "11800.00",
        tax_total: "1800.00",
        tax_breakdown: [{ rate: "0.1800", base: "10000.00", tax: "1800.00" }],
      }),
    ).toEqual([
      { key: "ht", label: "Total HT", amount: "10000.00" },
      { key: "tva-0.1800", label: "TVA (18 %)", amount: "1800.00" },
      { key: "ttc", label: "Total TTC", amount: "11800.00", strong: true },
    ]);
  });

  it("une ligne par taux, dans l'ordre reçu", () => {
    const rows = vatRecap({
      with_vat: true,
      total: "18600.00",
      tax_total: "2400.00",
      tax_breakdown: [
        { rate: "0.1000", base: "6000.00", tax: "600.00" },
        { rate: "0.1800", base: "10000.00", tax: "1800.00" },
      ],
    });
    expect(rows?.map((row) => row.label)).toEqual([
      "Total HT",
      "TVA (10 %)",
      "TVA (18 %)",
      "Total TTC",
    ]);
    expect(rows?.[0]?.amount).toBe("16200.00");
  });

  it("rien hors d'une vente « Avec TVA »", () => {
    expect(vatRecap({ with_vat: false, total: "10000.00", tax_total: "0.00" })).toBeNull();
    expect(vatRecap({ with_vat: null, total: "10059.94", tax_total: "59.94" })).toBeNull();
  });

  it("taux à décimale", () => {
    expect(vatLabel("0.0550")).toBe("TVA (5,5 %)");
  });
});
