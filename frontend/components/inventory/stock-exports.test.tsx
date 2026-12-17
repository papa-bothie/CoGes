import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { StockExports } from "@/components/pdf-export";
import { api } from "@/lib/api/client";
import { saveBlob } from "@/lib/files";
import { renderWithClient } from "@/test/render";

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
  permissions = ["inventory:read", "analytics:export"];
  places.hasReserve = true;
  vi.mocked(saveBlob).mockClear();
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

describe("état du stock par lieu (prompt 49 F3)", () => {
  it("avec un dépôt : choisir le lieu, puis PDF ou Excel de ce lieu", async () => {
    renderWithClient(<StockExports />);
    expect(screen.getByRole("button", { name: "Tout" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Au dépôt" }));
    await userEvent.click(screen.getByRole("button", { name: "Exporter en Excel" }));
    await waitFor(() => expect(saveBlob).toHaveBeenCalledWith(FILE, "Stock-depot.xlsx"));
    expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/stock/xlsx", {
      parseAs: "blob",
      params: { query: { location: "reserve" } },
    });
    await userEvent.click(screen.getByRole("button", { name: "Exporter en PDF" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/stock/pdf", {
        parseAs: "blob",
        params: { query: { location: "reserve" } },
      }),
    );
  });

  it("sans dépôt : aucun choix, le document d'avant et son Excel", async () => {
    places.hasReserve = false;
    renderWithClient(<StockExports />);
    expect(screen.queryByRole("button", { name: "Au dépôt" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Exporter en Excel" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/stock/xlsx", {
        parseAs: "blob",
        params: { query: {} },
      }),
    );
  });

  it("la page Dépôt impose le dépôt, sans choix", async () => {
    renderWithClient(<StockExports place="reserve" title="Le dépôt à ce jour" />);
    expect(screen.getByText("Le dépôt à ce jour")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tout" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Exporter en Excel" }));
    await waitFor(() =>
      expect(api.GET).toHaveBeenCalledWith("/api/v1/analytics/stock/xlsx", {
        parseAs: "blob",
        params: { query: { location: "reserve" } },
      }),
    );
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
