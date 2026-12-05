import { describe, expect, it } from "vitest";

import { articleCost, visibleRanks } from "@/lib/costs";

describe("articleCost", () => {
  it("rend le coût moyen au gérant quand il y a du stock", () => {
    expect(articleCost(true, "637.0000", "600.0000")).toBe("637.0000");
  });

  it("reprend le prix d'achat quand le coût moyen est nul", () => {
    expect(articleCost(true, "0.0000", "600.0000")).toBe("600.0000");
    expect(articleCost(true, null, "600.0000")).toBe("600.0000");
  });

  it("ne rend rien sans le droit, même si une valeur traînait", () => {
    expect(articleCost(false, "637.0000", "600.0000")).toBeNull();
  });
});

describe("visibleRanks", () => {
  it("garde « Gagné » pour le gérant", () => {
    expect(visibleRanks(true)[0]).toBe("margin");
  });

  it("retire « Gagné » pour les autres rôles", () => {
    expect(visibleRanks(false)).toEqual(["quantity", "revenue", "days_since_last_sale"]);
  });
});
