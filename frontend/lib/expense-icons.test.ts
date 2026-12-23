import { describe, expect, it } from "vitest";

import { EXPENSE_ICON_KEYS, guessExpenseIcon, sortExpenseTypes } from "./expense-icons";

describe("icônes des types de dépense (retouche du 23 décembre, ADR 0151)", () => {
  it("quinze icônes, dans l'ordre de la grille", () => {
    expect(EXPENSE_ICON_KEYS).toEqual([
      "droplet",
      "zap",
      "house",
      "utensils",
      "truck",
      "user",
      "smartphone",
      "wrench",
      "shopping_bag",
      "receipt",
      "landmark",
      "megaphone",
      "sparkles",
      "shield",
      "ellipsis",
    ]);
  });

  it("le nom propose seulement une icône de départ", () => {
    expect(guessExpenseIcon("Facture Senelec")).toBe("zap");
    expect(guessExpenseIcon("Frais bancaires")).toBe("landmark");
    expect(guessExpenseIcon("Nettoyage")).toBe("sparkles");
    expect(guessExpenseIcon("Gardien")).toBe("shield");
    expect(guessExpenseIcon("Divers")).toBe("ellipsis");
  });

  it("ordre alphabétique sans tenir compte des accents, « Autre » en dernier", () => {
    const names = ["Transport", "Autre", "eau", "Électricité", "Autres", "Loyer"];
    expect(sortExpenseTypes(names.map((name) => ({ name }))).map((t) => t.name)).toEqual([
      "eau",
      "Électricité",
      "Loyer",
      "Transport",
      "Autre",
      "Autres",
    ]);
  });
});
