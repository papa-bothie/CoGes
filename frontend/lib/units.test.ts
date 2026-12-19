import { describe, expect, it } from "vitest";

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { labels } from "./labels";
import {
  DECIMAL_UNITS,
  displayNumber,
  documentQty,
  fitsUnit,
  isCountedUnit,
  qtyWithUnit,
  quantityInputMode,
  UNIT_ORDER,
} from "./units";

describe("qtyWithUnit", () => {
  it("accorde l'unité au pluriel à partir de 2", () => {
    expect(qtyWithUnit("2.000", "sac")).toBe("2 sacs");
    expect(qtyWithUnit("1.000", "bouteille")).toBe("1 bouteille");
    expect(qtyWithUnit("40.000", "kg")).toBe("40 kg");
    expect(qtyWithUnit("3", "inconnue")).toBe("3 inconnue");
  });
});

describe("documentQty (ticket, facture, devis ; ADR 0112)", () => {
  it("écrit l'unité, sauf pour la pièce", () => {
    expect(documentQty("12.500", "m2")).toBe("12,5 m²");
    expect(documentQty("3.000", "seau")).toBe("3 seaux");
    expect(documentQty("2.000", "kg")).toBe("2 kg");
    expect(documentQty("4.000", "piece")).toBe("4");
    expect(documentQty("1.000", "")).toBe("1");
  });
});

describe("displayNumber", () => {
  it("lit un numéro de pièce comme la maquette : V-001044 → 1044", () => {
    expect(displayNumber("V-001044")).toBe("1044");
    expect(displayNumber("R-000007")).toBe("7");
    expect(displayNumber("SANS-NUMERO")).toBe("SANS-NUMERO");
  });
});

describe("unités nouvelles (ADR 0150)", () => {
  it("accorde m², m³ et seau", () => {
    expect(qtyWithUnit("12.500", "m2")).toBe("12,5 m²");
    expect(qtyWithUnit("3.250", "m3")).toBe("3,25 m³");
    expect(qtyWithUnit("1.000", "seau")).toBe("1 seau");
    expect(qtyWithUnit("3.000", "seau")).toBe("3 seaux");
  });

  it("propose les onze unités dans « Vendu par », chacune nommée", () => {
    expect(UNIT_ORDER).toHaveLength(11);
    expect(new Set(UNIT_ORDER)).toEqual(new Set(Object.keys(labels.units)));
    for (const unit of UNIT_ORDER) {
      expect(labels.products.unitChips[unit]).toBeTruthy();
      expect(labels.unitsPlural[unit]).toBeTruthy();
    }
    expect(labels.products.unitChips.m2).toBe("Mètre carré (m²)");
    expect(labels.products.unitChips.m3).toBe("Mètre cube (m³)");
  });
});

describe("décimales selon l'unité", () => {
  it("ne met la virgule au pavé que pour ce qui se mesure", () => {
    for (const unit of ["kg", "litre", "metre", "m2", "m3"]) {
      expect(quantityInputMode(unit)).toBe("decimal");
      expect(isCountedUnit(unit)).toBe(false);
    }
    for (const unit of ["piece", "carton", "paquet", "sac", "bouteille", "seau"]) {
      expect(quantityInputMode(unit)).toBe("numeric");
      expect(isCountedUnit(unit)).toBe(true);
    }
    expect(quantityInputMode(undefined)).toBe("decimal");
    expect(quantityInputMode("inconnue")).toBe("decimal");
  });

  it("refuse 2,5 seaux, accepte 2,5 m² ; virgule et point", () => {
    expect(fitsUnit("2,5", "seau")).toBe(false);
    expect(fitsUnit("2.5", "seau")).toBe(false);
    expect(fitsUnit("3", "seau")).toBe(true);
    expect(fitsUnit("12,5", "m2")).toBe(true);
  });

  it("est la même règle que celle du serveur", () => {
    const server = readFileSync(join(__dirname, "../../backend/app/core/units.py"), "utf8");
    const line = /DECIMAL_UNITS: frozenset\[str\] = frozenset\(\{([^}]*)\}\)/.exec(server);
    expect(line).not.toBeNull();
    const fromServer = new Set([...(line?.[1] ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]));
    expect(fromServer).toEqual(new Set(DECIMAL_UNITS));
  });
});

describe("le mot « catégorie »", () => {
  it("aucun « rayon » dans les textes affichés", () => {
    const source = readFileSync(join(__dirname, "labels.ts"), "utf8");
    expect(source.match(/rayon/gi) ?? []).toEqual([]);
  });
});
