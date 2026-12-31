import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { saveBlob } from "@/lib/files";
import { pdfPeriod } from "@/lib/pdf-export";
import { todayIn } from "@/lib/period";
import { renderWithClient } from "@/test/render";

import { PurchasesExport } from "./purchases-export";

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
  unwrap: async <T,>(promise: Promise<{ data: T }>) => (await promise).data,
}));

const FILE = new Blob(["x"]);
const SUPPLIERS = [
  { id: "s1", name: "Sandaga" },
  { id: "s2", name: "Pikine" },
];
const month = () => pdfPeriod("month", todayIn("Africa/Dakar"))!;
let document: object;

beforeEach(() => {
  permissions = ["debts:read", "analytics:export", "costs:read", "suppliers:read"];
  places.hasReserve = true;
  vi.mocked(saveBlob).mockClear();
  vi.mocked(api.POST)
    .mockReset()
    .mockResolvedValue({ data: {}, error: undefined, response: new Response(null) } as never);
  document = {
    data: FILE,
    error: undefined,
    response: new Response(null, {
      headers: { "Content-Disposition": 'attachment; filename="Achats.pdf"' },
    }),
  };
  vi.mocked(api.GET)
    .mockReset()
    .mockImplementation((async (path: string) =>
      path === "/api/v1/suppliers" ? { data: { items: SUPPLIERS, total: 2 } } : document) as never);
});

const press = (name: string) => userEvent.click(screen.getByRole("button", { name }));
const asked = (format: "pdf" | "xlsx", query: object) =>
  waitFor(() =>
    expect(api.GET).toHaveBeenCalledWith(`/api/v1/analytics/purchases/${format}`, {
      parseAs: "blob",
      params: { query },
    }),
  );

describe("export des achats (prompt 54, bloc A)", () => {
  it("sans rien choisir : tous les achats de ce mois", async () => {
    renderWithClient(<PurchasesExport />);
    await press("Exporter les achats");
    await press("Exporter en PDF");
    await asked("pdf", month());
    await waitFor(() => expect(saveBlob).toHaveBeenCalledWith(FILE, "Achats.pdf"));
    expect(screen.queryByText(/ne montre pas le prix d'achat/)).not.toBeInTheDocument();
  });

  it("fournisseurs, lieu et statut partent avec le PDF et l'Excel", async () => {
    renderWithClient(<PurchasesExport />);
    await press("Exporter les achats");
    await press("Choisir");
    expect(screen.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Exporter en Excel" })).toBeDisabled();
    await userEvent.click(await screen.findByRole("option", { name: "Sandaga" }));
    await userEvent.click(await screen.findByRole("option", { name: "Pikine" }));
    await press("Retirer Pikine");
    await press("Au dépôt");
    await press("Payées en partie");
    const query = {
      ...month(),
      supplier_id: ["s1"],
      location: "reserve",
      status: "partial",
    };
    await press("Exporter en PDF");
    await asked("pdf", query);
    await press("Exporter en Excel");
    await asked("xlsx", query);
  });

  it("sur la fiche d'un fournisseur : lui seul, sans choix", async () => {
    places.hasReserve = false;
    renderWithClient(<PurchasesExport supplier={SUPPLIERS[1]} />);
    await press("Exporter ses livraisons");
    expect(screen.getByRole("dialog", { name: "Livraisons de Pikine" })).toBeInTheDocument();
    expect(screen.queryByText("Quels fournisseurs ?")).not.toBeInTheDocument();
    expect(screen.queryByText("Reçu où ?")).not.toBeInTheDocument();
    await press("Exporter en Excel");
    await asked("xlsx", { ...month(), supplier_id: ["s2"] });
  });

  it("des dates absentes : rien ne part", async () => {
    renderWithClient(<PurchasesExport />);
    await press("Exporter les achats");
    await press("Choisir des dates");
    expect(screen.getByRole("button", { name: "Exporter en PDF" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Exporter en Excel" })).toBeDisabled();
  });

  it("trop long : la file reçoit les mêmes choix", async () => {
    document = {
      data: undefined,
      error: { error: { code: "report_too_large", message: "Trop long", details: { rows: 3200 } } },
      response: new Response(null, { status: 409 }),
    };
    renderWithClient(<PurchasesExport supplier={SUPPLIERS[0]} />);
    await press("Exporter ses livraisons");
    await press("À payer");
    await press("Exporter en PDF");
    await userEvent.click(await screen.findByRole("button", { name: "Préparer le PDF" }));
    const { from, to } = month();
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith(
        "/api/v1/exports/pdf",
        expect.objectContaining({
          body: {
            kind: "purchases",
            date_from: from,
            date_to: to,
            status: "due",
            supplier_ids: ["s1"],
          },
        }),
      ),
    );
  });

  it("sans les droits : rien ; sans voir les prix d'achat : c'est dit", async () => {
    permissions = ["debts:read"];
    const { unmount } = renderWithClient(<PurchasesExport />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    permissions = ["debts:read", "analytics:export"];
    renderWithClient(<PurchasesExport />);
    await press("Exporter les achats");
    expect(screen.getByText(/ne montre pas le prix d'achat/)).toBeInTheDocument();
    expect(screen.queryByText("Quels fournisseurs ?")).not.toBeInTheDocument();
  });
});
