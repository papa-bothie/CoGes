import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { ReserveState } from "@/lib/locations";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { ReserveOfferAction } from "./reserve-offer";

const t = labels.depot.sale;
let canTransfer = true;
const places: ReserveState & { loading: boolean } = {
  store: {
    id: "loc-s",
    name: "Magasin",
    kind: "store",
    is_active: true,
    created_at: "",
    product_count: 1,
  },
  reserve: {
    id: "loc-r",
    name: "Réserve",
    kind: "reserve",
    is_active: true,
    created_at: "",
    product_count: 1,
  },
  hasReserve: true,
  canUseReserve: true,
  emptyOnly: false,
  leftInReserve: 0,
  loading: false,
};

vi.mock("@/hooks/use-stock-places", () => ({ useStockPlaces: () => places }));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => canTransfer }));
vi.mock("@/lib/api/client", () => ({
  api: { POST: vi.fn(async () => ({ id: "t1" })) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  canTransfer = true;
  vi.mocked(api.POST).mockClear();
});

describe("Vendre : magasin court, réserve qui couvre (prompt 49, F2)", () => {
  it("transfère exactement le manque puis rejoue le geste", async () => {
    const onMoved = vi.fn();
    renderWithClient(
      <ReserveOfferAction
        offer={{ productId: "riz", missing: "3" }}
        unit="sac"
        onMoved={onMoved}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: t.move("3 sacs") }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/transfers",
      expect.objectContaining({
        body: {
          from_location_id: "loc-r",
          to_location_id: "loc-s",
          lines: [{ product_id: "riz", qty: "3" }],
          note: null,
        },
      }),
    );
    await vi.waitFor(() => expect(onMoved).toHaveBeenCalledOnce());
  });

  it("sans le droit de transférer : prévenir le gérant, aucun bouton", () => {
    canTransfer = false;
    renderWithClient(
      <ReserveOfferAction
        offer={{ productId: "riz", missing: "3" }}
        unit="sac"
        onMoved={vi.fn()}
      />,
    );
    expect(screen.getByText(t.askManager)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
