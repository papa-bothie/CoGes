import { describe, expect, it } from "vitest";

import type { Schemas } from "@/lib/api/schema";

import {
  missingFromReserve,
  placeQty,
  reserveState,
  transferPreview,
  reserveOfferFrom,
} from "./locations";

type Location = Schemas["LocationRead"];

const STORE: Location = {
  id: "s",
  name: "Magasin",
  kind: "store",
  is_active: true,
  created_at: "2026-12-16T10:00:00Z",
  product_count: 3,
};
const RESERVE: Location = { ...STORE, id: "r", name: "Réserve", kind: "reserve", product_count: 4 };

describe("reserveState", () => {
  it("une boutique sans Réserve n'en montre aucune", () => {
    const state = reserveState([STORE], ["stock_locations"]);
    expect(state.hasReserve).toBe(false);
    expect(state.canUseReserve).toBe(true);
    expect(state.emptyOnly).toBe(false);
  });

  it("une boutique Business avec Réserve range et transfère dans les deux sens", () => {
    const state = reserveState([STORE, RESERVE], ["stock_locations"]);
    expect(state.reserve?.id).toBe("r");
    expect(state.emptyOnly).toBe(false);
    expect(state.leftInReserve).toBe(0);
  });

  it("repassée sur Pro, la Réserve ne fait que se vider, et le bandeau dit combien", () => {
    const state = reserveState([STORE, RESERVE], ["documents"]);
    expect(state.hasReserve).toBe(true);
    expect(state.emptyOnly).toBe(true);
    expect(state.leftInReserve).toBe(4);
  });

  it("une Réserve fermée n'est plus montrée", () => {
    expect(reserveState([STORE, { ...RESERVE, is_active: false }], []).hasReserve).toBe(false);
  });
});

describe("placeQty", () => {
  it("lit le lieu demandé, 0 s'il n'y en a jamais eu", () => {
    const line = {
      locations: [
        { location_id: "s", kind: "store" as const, name: "Magasin", qty_on_hand: "8.000" },
      ],
    };
    expect(placeQty(line, "store")).toBe("8.000");
    expect(placeQty(line, "reserve")).toBe("0");
    expect(placeQty(undefined, "store")).toBe("0");
  });
});

describe("transferPreview", () => {
  it("Réserve 30 → 25, Magasin 8 → 13", () => {
    expect(transferPreview("30", "8", "5")).toEqual({
      fromAfter: "25",
      toAfter: "13",
      short: false,
    });
  });

  it("au-delà du départ, la ligne le dit avant le serveur", () => {
    expect(transferPreview("2.000", "0", "3").short).toBe(true);
  });
});

describe("missingFromReserve", () => {
  it("le manque, quand la Réserve le couvre", () => {
    expect(missingFromReserve("3", "1.000", "12.000")).toBe("2.000");
  });

  it("rien quand la Réserve est trop courte : on ne déplace pas pour une vente bloquée", () => {
    expect(missingFromReserve("5", "2", "2")).toBeNull();
  });

  it("rien quand le Magasin suffit", () => {
    expect(missingFromReserve("2", "5", "10")).toBeNull();
  });
});

describe("reserveOfferFrom", () => {
  const refusal = (details: Record<string, unknown>, code = "insufficient_stock") => ({
    code,
    details,
  });
  const PID = "11111111-2222-3333-4444-555555555555";

  it("propose exactement le manque quand la réserve le couvre", () => {
    expect(
      reserveOfferFrom(
        refusal({ product_id: PID, requested: "5", available: "2", in_reserve: "30" }),
      ),
    ).toEqual({ productId: PID, missing: "3" });
  });

  it("ne propose rien si la réserve ne couvre pas tout le manque", () => {
    expect(
      reserveOfferFrom(
        refusal({ product_id: PID, requested: "5", available: "2", in_reserve: "2" }),
      ),
    ).toBeNull();
  });

  it("ne propose rien sans réserve ni pour un autre refus", () => {
    expect(
      reserveOfferFrom(refusal({ product_id: PID, requested: "5", available: "2" })),
    ).toBeNull();
    expect(
      reserveOfferFrom(
        refusal(
          { product_id: PID, requested: "5", available: "2", in_reserve: "30" },
          "sale_not_draft",
        ),
      ),
    ).toBeNull();
    expect(reserveOfferFrom(new Error("réseau"))).toBeNull();
  });
});
