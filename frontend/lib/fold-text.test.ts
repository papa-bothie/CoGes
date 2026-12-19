import { describe, expect, it } from "vitest";

import { foldText, matchesText } from "./fold-text";

describe("foldText", () => {
  it("ôte accents et majuscules, réduit les espaces", () => {
    expect(foldText("  Café   ÉPICÉ ")).toBe("cafe epice");
  });

  it("écrit œ et æ en deux lettres", () => {
    expect(foldText("Cœur de bœuf ŒUF Ætna ex æquo")).toBe("coeur de boeuf oeuf aetna ex aequo");
  });

  it("« coeur » trouve « Cœur »", () => {
    expect(matchesText("Cœur de palmier", "coeur")).toBe(true);
    expect(matchesText("Coeur de palmier", "cœur")).toBe(true);
  });
});
