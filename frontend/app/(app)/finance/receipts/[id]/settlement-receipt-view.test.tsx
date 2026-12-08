import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { SettlementReceiptView } from "./settlement-receipt-view";

/** `?format=` de l'adresse ; `settings` : le format réglé dans « Ma boutique ». */
let search = "";
let settings: "ticket" | "a4" = "ticket";
const replace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/finance/receipts/st1",
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { company: { receipt_format: settings } } }),
}));
vi.mock("@/lib/files", () => ({ saveBlob: vi.fn() }));
vi.mock("@/lib/pdf-share", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/pdf-share")>()),
  pdfFromResponse: vi.fn(async () => ({ blob: new Blob(["%PDF"]), filename: "Recu.pdf" })),
}));

const RECEIPT = {
  settlement_id: "st1",
  receipt_no: "RG-000012",
  received_at: "2026-12-07T10:30:00Z",
  cancelled: false,
  company: {
    name: "Boutique Keur Fatou",
    currency: "XOF",
    address: "Rue 10, Médina, Dakar",
    phone: "77 123 45 67",
    receipt_footer: null,
    logo_updated_at: null,
  },
  customer: { id: "c1", code: "CLI-0001", name: "Moussa Fall", phone: "77 000 00 00" },
  received_by: "Fatou",
  parts: [
    { method: "cash", amount: "5000.00", cancelled: false },
    { method: "wave", amount: "3000.00", cancelled: false },
  ],
  amount: "8000.00",
  lines: [
    {
      debt_id: "d1",
      sale_id: "s1",
      sale_no: "V-000042",
      invoice_date: "2026-11-20T09:00:00Z",
      principal: "10000.00",
      paid_before: "4000.00",
      paid_now: "6000.00",
      balance_after: "0.00",
    },
  ],
  balance_after: "3000.00",
};

let current: typeof RECEIPT = RECEIPT;

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(async () => current) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

/** Le style `@page` posé par la page. */
const printStyle = () =>
  [...document.querySelectorAll("style")].map((node) => node.textContent ?? "").join("\n");

beforeEach(() => {
  current = RECEIPT;
  search = "";
  settings = "ticket";
  replace.mockReset();
  vi.mocked(api.GET).mockClear();
});

describe("Reçu de règlement (ADR 0142)", () => {
  it("dit chaque facture, les moyens, le montant reçu et le reste dû", async () => {
    current = RECEIPT;
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    const inside = within(receipt);
    expect(inside.getByText("REÇU DE RÈGLEMENT")).toBeInTheDocument();
    expect(inside.getByText("Client : Moussa Fall")).toBeInTheDocument();
    expect(inside.getByText("Reçu par : Fatou")).toBeInTheDocument();
    expect(inside.getByText(/Facture n° 42 du 20\/11\/2026/)).toBeInTheDocument();
    expect(inside.getByText("Espèces")).toBeInTheDocument();
    expect(inside.getByText("Wave")).toBeInTheDocument();
    expect(inside.getByText(/^8\s000\sF$/)).toBeInTheDocument();
    expect(inside.getByText("RESTE DÛ").nextSibling).toHaveTextContent(/^3\s000\sF$/);
    expect(inside.queryByText("REÇU ANNULÉ")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Télécharger le PDF" })).toBeEnabled();
  });

  it("un encaissement annulé garde son reçu, marqué annulé", async () => {
    current = {
      ...RECEIPT,
      cancelled: true,
      parts: RECEIPT.parts.map((part) => ({ ...part, cancelled: true })),
    };
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    expect(within(receipt).getByText("REÇU ANNULÉ")).toBeInTheDocument();
    expect(within(receipt).getByText("Espèces (annulé)")).toBeInTheDocument();
  });
});

describe("Reçu de règlement en A4 (correctif des blocs R et E)", () => {
  const group = () => screen.getByRole("group", { name: "Format" });

  it("sans choix dans l'adresse, le format des Réglages : A4", async () => {
    settings = "a4";
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    const inside = within(receipt);
    expect(within(group()).getByRole("button", { name: "Format A4" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    // Feuille A4 : grand titre, numéro, personne, tableau des factures réglées.
    expect(inside.getByText("REÇU")).toBeInTheDocument();
    expect(inside.getByText("RG-000012")).toBeInTheDocument();
    expect(inside.getByText("Moussa Fall")).toBeInTheDocument();
    expect(inside.getByRole("region", { name: "Factures réglées" })).toBeInTheDocument();
    const headers = inside.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual(["Facture", "Date", "Montant", "Déjà payé", "Payé ce jour", "Reste"]);
    const line = inside.getByTestId("settlement-line");
    expect(within(line).getByText("Facture n° 42")).toBeInTheDocument();
    expect(within(line).getByText("20/11/2026")).toBeInTheDocument();
    expect(within(line).getByText(/^10\s000\sF$/)).toBeInTheDocument();
    expect(within(line).getByText(/^6\s000\sF$/)).toBeInTheDocument();
    expect(inside.getByText("Montant reçu").nextSibling).toHaveTextContent(/^8\s000\sF$/);
    expect(inside.getByText("Reste dû après ce règlement").nextSibling).toHaveTextContent(
      /^3\s000\sF$/,
    );
    expect(inside.getByText("Wave")).toBeInTheDocument();
    // Impression : la feuille A4, numérotée en bas de page.
    expect(printStyle()).toContain("size: A4");
  });

  it("sans choix dans l'adresse, le format des Réglages : ticket", async () => {
    settings = "ticket";
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    await screen.findByRole("article", { name: "Reçu n° 12" });
    expect(screen.getByText("REÇU DE RÈGLEMENT")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    expect(printStyle()).toContain("size: 80mm auto");
  });

  it("?format=a4 l'emporte sur les Réglages, et le choix réécrit l'adresse", async () => {
    settings = "ticket";
    search = "format=a4";
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    await screen.findByRole("table");
    fireEvent.click(within(group()).getByRole("button", { name: "Petit ticket (caisse)" }));
    // Le format des Réglages ne s'écrit pas dans l'adresse.
    expect(replace).toHaveBeenCalledWith("/finance/receipts/st1", { scroll: false });
  });

  it("choisir l'A4 quand les Réglages disent ticket l'écrit dans l'adresse", async () => {
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    await screen.findByRole("article", { name: "Reçu n° 12" });
    fireEvent.click(within(group()).getByRole("button", { name: "Format A4" }));
    expect(replace).toHaveBeenCalledWith("/finance/receipts/st1?format=a4", { scroll: false });
  });

  it.each([
    ["", "a4", "a4"],
    ["", "ticket", "ticket"],
    ["format=a4", "ticket", "a4"],
    ["format=ticket", "a4", "ticket"],
  ] as const)(
    "adresse « %s », Réglages %s : le PDF demandé est en %s",
    async (query, set, sent) => {
      search = query;
      settings = set;
      renderWithClient(<SettlementReceiptView settlementId="st1" />);
      await screen.findByRole("article", { name: "Reçu n° 12" });
      fireEvent.click(screen.getByRole("button", { name: "Télécharger le PDF" }));
      await waitFor(() =>
        expect(api.GET).toHaveBeenCalledWith("/api/v1/settlements/{settlement_id}/receipt/pdf", {
          params: { path: { settlement_id: "st1" }, query: { format: sent } },
          parseAs: "blob",
        }),
      );
    },
  );

  it("un encaissement annulé est marqué « REÇU ANNULÉ » sur la feuille A4", async () => {
    settings = "a4";
    current = { ...RECEIPT, cancelled: true };
    renderWithClient(<SettlementReceiptView settlementId="st1" />);
    const receipt = await screen.findByRole("article", { name: "Reçu n° 12" });
    // En toutes lettres sous le numéro, et en tampon (décoratif).
    expect(within(receipt).getAllByText("REÇU ANNULÉ")).toHaveLength(2);
  });
});
