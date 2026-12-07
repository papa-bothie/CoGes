import { describe, expect, it } from "vitest";

import { cashChange, checkSplit, nextMethod, splitParts, type SplitLine } from "./payment-split";

const MIX: SplitLine[] = [
  { method: "cash", amount: "5000" },
  { method: "wave", amount: "12500" },
];

describe("paiement mixte (ADR 0141)", () => {
  it("additionne les parts et dit le reste", () => {
    expect(checkSplit(MIX, 17500n)).toEqual({ total: 17500n, rest: 0n, error: null });
    expect(checkSplit(MIX, 20000n)).toEqual({ total: 17500n, rest: 2500n, error: null });
  });

  it("refuse plus que le total, un moyen en double, une ligne vide", () => {
    expect(checkSplit(MIX, 15000n).error).toBe("too_much");
    expect(
      checkSplit(
        [
          { method: "cash", amount: "1000" },
          { method: "cash", amount: "1000" },
        ],
        5000n,
      ).error,
    ).toBe("duplicate");
    expect(checkSplit([...MIX, { method: "card", amount: "" }], 30000n).error).toBe("empty_line");
  });

  it("un encaissement exige la somme exacte", () => {
    expect(checkSplit(MIX, 20000n, { exact: true }).error).toBe("not_equal");
    expect(checkSplit(MIX, 17500n, { exact: true }).error).toBeNull();
  });

  it("propose le premier moyen libre, quatre lignes au plus", () => {
    expect(nextMethod(MIX)).toBe("orange_money");
    expect(
      nextMethod([
        ...MIX,
        { method: "orange_money", amount: "1" },
        { method: "card", amount: "1" },
      ]),
    ).toBeNull();
  });

  it("rend la monnaie sur la part en espèces seulement", () => {
    expect(cashChange(MIX, "10000")).toBe(5000n);
    expect(cashChange(MIX, "5000")).toBeNull();
    expect(cashChange([{ method: "wave", amount: "17500" }], "20000")).toBeNull();
  });

  it("envoie les montants nettoyés, dans l'ordre", () => {
    expect(splitParts(MIX)).toEqual([
      { method: "cash", amount: "5000" },
      { method: "wave", amount: "12500" },
    ]);
  });
});
