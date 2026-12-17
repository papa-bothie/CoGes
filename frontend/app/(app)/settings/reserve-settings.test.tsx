import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { ReserveState } from "@/lib/locations";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { ReserveSettings } from "./reserve-settings";

const t = labels.depot.settings;
const STORE = {
  id: "loc-s",
  name: "Magasin",
  kind: "store",
  is_active: true,
  created_at: "",
  product_count: 0,
} as const;
const RESERVE = {
  id: "loc-r",
  name: "Réserve",
  kind: "reserve",
  is_active: true,
  created_at: "",
  product_count: 2,
} as const;
let places: ReserveState & { loading: boolean };
let manager = true;

vi.mock("@/hooks/use-stock-places", () => ({ useStockPlaces: () => places }));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => manager }));
vi.mock("@/lib/api/client", () => ({
  api: { POST: vi.fn(async () => ({ id: "loc-r" })) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const base = {
  store: STORE,
  reserve: null,
  hasReserve: false,
  canUseReserve: true,
  emptyOnly: false,
  leftInReserve: 0,
  loading: false,
};

beforeEach(() => {
  manager = true;
  places = { ...base };
  vi.mocked(api.POST).mockClear();
});

describe("Réglage « Dépôt » (prompt 49, F2)", () => {
  it("le gérant Business active le dépôt", async () => {
    renderWithClient(<ReserveSettings />);
    expect(screen.getByText(t.text)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: t.activate }));
    expect(api.POST).toHaveBeenCalledWith("/api/v1/inventory/locations/reserve");
  });

  it("sur Pro : le bloc reste visible, badge Business et « Passer à Business », jamais « Activer »", () => {
    places = { ...base, canUseReserve: false };
    renderWithClient(<ReserveSettings />);
    const block = screen.getByRole("region", { name: /Dépôt/ });
    expect(block).toHaveTextContent(labels.settingsScreens.locked.badge);
    expect(screen.getByText(t.proText)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: t.upgrade })).toHaveAttribute(
      "href",
      "/settings/subscription",
    );
    expect(screen.queryByRole("button", { name: t.activate })).toBeNull();
  });

  it("activée, le dit ; repassée sur Pro, dit ce qui reste permis", () => {
    places = { ...base, reserve: RESERVE, hasReserve: true };
    const second = renderWithClient(<ReserveSettings />);
    expect(screen.getByText(t.active)).toBeInTheDocument();
    second.unmount();

    places = {
      ...base,
      reserve: RESERVE,
      hasReserve: true,
      canUseReserve: false,
      emptyOnly: true,
      leftInReserve: 2,
    };
    renderWithClient(<ReserveSettings />);
    expect(screen.getByText(t.emptyOnly)).toBeInTheDocument();
  });

  it("rien pour qui n'est pas gérant", () => {
    manager = false;
    const { container } = renderWithClient(<ReserveSettings />);
    expect(container).toBeEmptyDOMElement();
  });
});
