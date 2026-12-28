import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PlaceFigures } from "@/components/inventory/place-tone";
import type { Schemas } from "@/lib/api/schema";

/** La fiche d'un article : quantité et valeur de chaque lieu (prompt 53, ADR 0155). */
const line = (over: Partial<Schemas["StockLine"]> = {}) =>
  ({
    qty_on_hand: "38.000",
    stock_value: "190000.00",
    store_value: "40000.00",
    reserve_value: "150000.00",
    locations: [
      { location_id: "s", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
      { location_id: "r", kind: "reserve", name: "Réserve", qty_on_hand: "30.000" },
    ],
    ...over,
  }) as Schemas["StockLine"];

describe("PlaceFigures", () => {
  it("le gérant lit la quantité et la valeur de chaque lieu", () => {
    render(<PlaceFigures line={line()} currency="XOF" />);
    const [store, reserve, total] = screen.getAllByRole("listitem");
    expect(store).toHaveTextContent(/En boutique 8\s?· 40\s000\sF/);
    expect(reserve).toHaveTextContent(/Au dépôt 30\s?· 150\s000\sF/);
    expect(total).toHaveTextContent(/Total 38\s?· 190\s000\sF/);
  });

  it("sans valeur envoyée, les quantités seules", () => {
    render(
      <PlaceFigures
        line={line({ stock_value: null, store_value: null, reserve_value: null })}
        currency="XOF"
      />,
    );
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "En boutique 8",
      "Au dépôt 30",
      "Total 38",
    ]);
  });
});
