import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { RightsView } from "./rights-view";

const t = labels.settingsScreens.rights;
const home = t.groups.home!;

vi.mock("@/hooks/use-permission", () => ({ usePermission: () => true }));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async () => ({
      abilities: [
        { key: "base", label: "Accueil", permissions: [], locked: true, group: null },
        {
          key: "home_cash",
          label: "Voir la caisse du jour",
          permissions: [],
          locked: false,
          group: "home",
        },
        {
          key: "home_trend",
          label: "Voir le graphique",
          permissions: [],
          locked: false,
          group: "home",
        },
        { key: "sell", label: "Vendre", permissions: [], locked: false, group: null },
      ],
      roles: [
        {
          role_id: "r-vendeur",
          name: "vendeur",
          label: "Vendeur",
          locked: false,
          abilities: ["base", "home_trend", "sell"],
          partial: [],
        },
      ],
    })),
    PUT: vi.fn(() => new Promise(() => undefined)),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

describe("Qui peut faire quoi : « Sur l'accueil » (ADR 0146)", () => {
  it("un seul intertitre par groupe, avant sa première ligne, dans le tableau et la liste", async () => {
    renderWithClient(<RightsView />);
    const titles = await screen.findAllByText(home.title);
    expect(titles).toHaveLength(2); // tableau (ordinateur) et liste (téléphone)
    expect(screen.getByRole("columnheader", { name: new RegExp(home.title) })).toHaveAttribute(
      "scope",
      "colgroup",
    );
    const [cash] = screen.getAllByRole("button", {
      name: t.aria("Voir la caisse du jour", "Vendeur"),
    });
    expect(cash).toHaveAttribute("aria-pressed", "false");
    const [trend] = screen.getAllByRole("button", { name: t.aria("Voir le graphique", "Vendeur") });
    expect(trend).toHaveAttribute("aria-pressed", "true");
  });
});
