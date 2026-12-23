import { describe, expect, it } from "vitest";

import type { Schemas } from "@/lib/api/schema";

import { MAX_TILES, missingReason, splitTypes } from "./expense-form";

type Category = Schemas["ExpenseCategoryRead"];

function type(name: string, uses: number, day: number, hidden = false): Category {
  return {
    id: name,
    name,
    kind: "variable",
    icon: null,
    hidden,
    uses_90d: uses,
    has_expenses: uses > 0,
    created_at: `2026-12-${String(day).padStart(2, "0")}T10:00:00Z`,
  };
}

describe("Pour quoi ? (ADR 0151)", () => {
  it("4 types ou moins : tous en tuiles, dans l'ordre de création", () => {
    const { tiles, others } = splitTypes([
      type("Eau", 9, 3),
      type("Loyer", 0, 1),
      type("Taxi", 2, 2),
    ]);
    expect(tiles.map((t) => t.name)).toEqual(["Loyer", "Taxi", "Eau"]);
    expect(others).toEqual([]);
  });

  it("au-delà : les 4 plus utilisés sur 90 jours, les autres dans la liste", () => {
    const all = [
      type("Loyer", 1, 1),
      type("Courant", 8, 2),
      type("Eau", 3, 3),
      type("Taxi", 12, 4),
      type("Salaires", 0, 5),
      type("Repas", 5, 6),
    ];
    const { tiles, others } = splitTypes(all);
    expect(tiles).toHaveLength(MAX_TILES);
    expect(tiles.map((t) => t.name)).toEqual(["Taxi", "Courant", "Repas", "Eau"]);
    expect(others.map((t) => t.name)).toEqual(["Loyer", "Salaires"]);
  });

  it("« Autre type ▾ » : par ordre alphabétique, « Autre » en dernier", () => {
    const all = [
      type("Taxi", 9, 1),
      type("Loyer", 9, 2),
      type("Eau", 9, 3),
      type("Courant", 9, 4),
      type("Autre", 0, 5),
      type("Salaires", 0, 6),
      type("Électricité", 0, 7),
    ];
    expect(splitTypes(all).others.map((t) => t.name)).toEqual(["Électricité", "Salaires", "Autre"]);
  });

  it("à égalité, le plus ancien d'abord", () => {
    const all = ["A", "B", "C", "D", "E"].map((name, index) => type(name, 0, index + 1));
    expect(splitTypes(all).tiles.map((t) => t.name)).toEqual(["A", "B", "C", "D"]);
  });

  it("un type caché ne paraît nulle part", () => {
    const { tiles, others } = splitTypes([type("Loyer", 0, 1), type("Ancien", 9, 2, true)]);
    expect([...tiles, ...others].map((t) => t.name)).toEqual(["Loyer"]);
  });
});

describe("Le bouton dit pourquoi il est grisé", () => {
  it("type, puis montant, puis trop grand", () => {
    expect(missingReason(undefined, "15000")).toBe("type");
    expect(missingReason("loyer", "")).toBe("amount");
    expect(missingReason("loyer", "0")).toBe("amount");
    expect(missingReason("loyer", "-500")).toBe("amount");
    expect(missingReason("loyer", "1000000000000")).toBe("too_big");
    expect(missingReason("loyer", "15000")).toBeNull();
  });
});
