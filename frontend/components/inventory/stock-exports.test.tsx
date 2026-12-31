import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { saveBlob } from "@/lib/files";
import { renderWithClient } from "@/test/render";

import { StockSituation } from "./stock-situation";
import { TransfersExport } from "./transfers-export";

let permissions: string[] = [];
const places = vi.hoisted(() => ({ hasReserve: true }));

vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { permissions } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", async () => {
  const { can } = await import("@/lib/permissions");
  return { usePermission: (rule: never) => can(permissions, rule) };
});
vi.mock("@/hooks/use-stock-places", () => ({
  useStockPlaces: () => ({ hasReserve: places.hasReserve }),
}));
vi.mock("@/lib/api/queries/categories", () => ({
  useCategories: () => ({
    data: [
      { id: "c1", name: "Boissons", parent_id: null },
      { id: "c2", name: "Riz", parent_id: null },
    ],
  }),
}));
vi.mock("@/lib/files", async (original) => ({
  ...(await original<typeof import("@/lib/files")>()),
  saveBlob: vi.fn(),
}));
vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const FILE = new Blob(["x"]);

beforeEach(() => {
  permissions = ["inventory:read", "analytics:export", "analytics:read", "costs:read"];
  places.hasReserve = true;
  vi.mocked(saveBlob).mockClear();
  vi.mocked(api.POST).mockReset();
  vi.mocked(api.GET)
    .mockReset()
    .mockResolvedValue({
      data: FILE,
      error: undefined,
      response: new Response(null, {
        headers: { "Content-Disposition": 'attachment; filename="Stock-depot.xlsx"' },
      }),
    } as never);
});

const open = () =>
  userEvent.click(screen.getByRole("button", { name: "Imprimer la situation du stock" }));
const press = (name: string) => userEvent.click(screen.getByRole("button", { name }));
const asked = (format: "pdf" | "xlsx", query: object) =>
  waitFor(() =>
    expect(api.GET).toHaveBeenCalledWith(`/api/v1/analytics/stock/${format}`, {
      parseAs: "blob",
      params: { query },
    }),
  );

describe("situation du stock à imprimer (prompt 54, bloc S)", () => {
  it("sans rien choisir : tout le stock, avec les valeurs", async () => {
    renderWithClient(<StockSituation />);
    await open();
    expect(screen.getByRole("button", { name: "Tout" })).toHaveAttribute("aria-pressed", "true");
    await press("Exporter en Excel");
    await asked("xlsx", { location: "all" });
    await waitFor(() => expect(saveBlob).toHaveBeenCalledWith(FILE, "Stock-depot.xlsx"));
  });

  it("le lieu, des catégories, l'état et les valeurs partent avec le PDF et l'Excel", async () => {
    renderWithClient(<StockSituation />);
    await open();
    await press("En boutique");
    await press("Des catégories");
    expect(screen.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
    expect(screen.getByText("Choisissez au moins une catégorie.")).toBeInTheDocument();
    await userEvent.click(await screen.findByText("Boissons"));
    await userEvent.click(await screen.findByText("Riz"));
    await userEvent.click(screen.getByLabelText("Seulement les articles en stock"));
    await userEvent.click(screen.getByLabelText(/Seulement à surveiller/));
    await press("Sans les valeurs");
    const query = {
      location: "store",
      category_id: ["c1", "c2"],
      in_stock: true,
      watch: true,
      values: false,
    };
    await press("Exporter en PDF");
    await asked("pdf", query);
    await press("Exporter en Excel");
    await asked("xlsx", query);
  });

  it("trop long : la file reçoit les mêmes choix", async () => {
    vi.mocked(api.GET).mockResolvedValue({
      data: undefined,
      error: { error: { code: "report_too_large", message: "Trop long", details: { rows: 3200 } } },
      response: new Response(null, { status: 409 }),
    } as never);
    vi.mocked(api.POST).mockResolvedValue({
      error: undefined,
      response: new Response(null, { status: 202 }),
    } as never);
    renderWithClient(<StockSituation />);
    await open();
    await press("Des catégories");
    await userEvent.click(await screen.findByText("Riz"));
    await press("Sans les valeurs");
    await press("Exporter en PDF");
    await userEvent.click(await screen.findByRole("button", { name: "Préparer le PDF" }));
    await screen.findByRole("status");
    const [, init] = vi.mocked(api.POST).mock.calls[0]! as unknown as [string, { body: unknown }];
    expect(init.body).toEqual({
      kind: "stock",
      location: "all",
      category_ids: ["c2"],
      values: false,
    });
  });

  it("sans dépôt : aucun choix de lieu", async () => {
    places.hasReserve = false;
    renderWithClient(<StockSituation />);
    await open();
    expect(screen.queryByRole("button", { name: "Au dépôt" })).not.toBeInTheDocument();
    await press("Exporter en Excel");
    await asked("xlsx", {});
  });

  it("la page Dépôt impose le dépôt, sans les choix d'état qui n'y disent rien", async () => {
    renderWithClient(<StockSituation place="reserve" />);
    await open();
    expect(screen.queryByRole("button", { name: "Tout" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await press("Exporter en PDF");
    await asked("pdf", { location: "reserve" });
  });

  it("sans voir les prix d'achat : aucun choix de valeurs", async () => {
    permissions = ["inventory:read", "analytics:export", "analytics:read"];
    renderWithClient(<StockSituation />);
    await open();
    expect(screen.queryByRole("button", { name: "Avec les valeurs" })).not.toBeInTheDocument();
    expect(screen.queryByText(/valeur totale s'imprime/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Seulement les articles en stock"));
    expect(screen.getByText(/valeur totale s'imprime/)).toBeInTheDocument();
  });

  it("sans le droit d'exporter : aucun bouton", () => {
    permissions = ["inventory:read", "costs:read"];
    const { container } = renderWithClient(<StockSituation />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("historique des transferts (prompt 49 F3)", () => {
  it("sur la période choisie, en PDF ou en Excel", async () => {
    renderWithClient(<TransfersExport />);
    await userEvent.click(screen.getByRole("button", { name: "Choisir des dates" }));
    await userEvent.type(screen.getByLabelText("Du"), "2026-12-01");
    await userEvent.type(screen.getByLabelText("Au"), "2026-12-15");
    await userEvent.click(screen.getByRole("button", { name: "Exporter en Excel" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/transfers/xlsx", {
        parseAs: "blob",
        params: { query: { from: "2026-12-01", to: "2026-12-15" } },
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Exporter en PDF" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/transfers/pdf", {
        parseAs: "blob",
        params: { query: { from: "2026-12-01", to: "2026-12-15" } },
      }),
    );
  });

  it("des dates inversées : la règle s'écrit, rien ne part", async () => {
    renderWithClient(<TransfersExport />);
    await userEvent.click(screen.getByRole("button", { name: "Choisir des dates" }));
    await userEvent.type(screen.getByLabelText("Du"), "2026-12-15");
    await userEvent.type(screen.getByLabelText("Au"), "2026-12-01");
    expect(screen.getByText(/Choisissez deux dates dans l'ordre/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
  });

  it("sans le droit d'exporter : rien", () => {
    permissions = ["inventory:read"];
    const { container } = renderWithClient(<TransfersExport />);
    expect(container).toBeEmptyDOMElement();
  });
});
