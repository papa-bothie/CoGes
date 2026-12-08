import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { StatementView } from "./statement-view";

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { company: { receipt_format: "ticket" } } }),
}));

const COMPANY = {
  name: "Boutique Keur Fatou",
  currency: "XOF",
  address: "Rue 10, Médina, Dakar",
  phone: "77 123 45 67",
  email: null,
  receipt_footer: null,
  logo_updated_at: null,
};

const STATEMENT = {
  company: COMPANY,
  customer: { id: "c1", code: "CLI-0001", name: "Moussa Fall", phone: "77 000 00 00" },
  supplier: { id: "f1", code: "FRN-0001", name: "Grossiste Diop", phone: null },
  period_from: "2026-11-01",
  period_to: "2026-12-07",
  opening_balance: "2000.00",
  total_debit: "10000.00",
  total_credit: "4000.00",
  closing_balance: "8000.00",
  lines: [
    {
      at: "2026-11-20T09:00:00Z",
      kind: "invoice",
      label: "Facture n° 42",
      debt_id: "d1",
      sale_id: "s1",
      sale_no: "V-000042",
      debit: "10000.00",
      credit: "0.00",
      balance: "12000.00",
    },
    {
      at: "2026-12-01T09:00:00Z",
      kind: "payment",
      label: "Règlement Espèces, reçu n° 3",
      debt_id: "d1",
      sale_id: "s1",
      sale_no: "V-000042",
      debit: "0.00",
      credit: "4000.00",
      balance: "8000.00",
    },
  ],
};

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(async () => STATEMENT) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

/** Le style `@page` posé par la page. */
const printStyle = () =>
  [...document.querySelectorAll("style")].map((node) => node.textContent ?? "").join("\n");

describe("Relevé imprimé en A4 (complément des ADR 0143 et 0144)", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("« Imprimer » lance l'impression de la feuille A4 numérotée", async () => {
    const print = vi.spyOn(window, "print").mockImplementation(() => undefined);
    renderWithClient(<StatementView kind="customer" personId="c1" />);
    const button = await screen.findByRole("button", { name: "Imprimer" });
    fireEvent.click(button);
    expect(print).toHaveBeenCalledTimes(1);
    expect(printStyle()).toContain("size: A4");
    expect(printStyle()).toContain("counter(page)");
  });

  it("à l'impression, champs de date et boutons cachés ; la feuille A4 seule paraît", async () => {
    renderWithClient(<StatementView kind="customer" personId="c1" />);
    const sheet = await screen.findByTestId("statement-sheet");
    // Absente de l'écran, seule à l'impression.
    expect(sheet).toHaveClass("hidden", "print:block");
    expect(screen.getByLabelText("Du").closest(".print\\:hidden")).not.toBeNull();
    expect(
      screen.getByRole("button", { name: "Imprimer" }).closest(".print\\:hidden"),
    ).not.toBeNull();
    expect(screen.getByRole("link", { name: /Retour à la fiche/ }).className).toContain(
      "print:hidden",
    );
  });

  it("en-tête : boutique, titre, période, soldes au début et à la fin ; tableau des mouvements", async () => {
    renderWithClient(<StatementView kind="customer" personId="c1" />);
    const sheet = within(await screen.findByTestId("statement-sheet"));
    expect(sheet.getByText("Boutique Keur Fatou")).toBeInTheDocument();
    expect(sheet.getByRole("list", { name: "Coordonnées de la boutique" })).toBeInTheDocument();
    expect(sheet.getByText("RELEVÉ DE COMPTE")).toBeInTheDocument();
    expect(sheet.getByText("Client")).toBeInTheDocument();
    expect(sheet.getByText("Moussa Fall")).toBeInTheDocument();
    const facts = sheet.getByText("Au").closest("dl")!;
    expect(within(facts).getByText("01/11/2026")).toBeInTheDocument();
    expect(within(facts).getByText("07/12/2026")).toBeInTheDocument();
    expect(within(facts).getByText("Solde au début").nextSibling).toHaveTextContent(/^2\s000\sF$/);
    expect(within(facts).getByText("Reste dû au 07/12/2026").nextSibling).toHaveTextContent(
      /^8\s000\sF$/,
    );
    const headers = sheet.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual(["Date", "Opération", "Facturé", "Réglé", "Reste"]);
    const lines = sheet.getAllByTestId("statement-sheet-line");
    expect(lines).toHaveLength(2);
    expect(within(lines[0]!).getByText("Facture n° 42")).toBeInTheDocument();
    expect(within(lines[1]!).getByText(/^4\s000\sF$/)).toBeInTheDocument();
    expect(sheet.getByText("Relevé édité avec")).toBeInTheDocument();
  });

  it("relevé d'un fournisseur : ses mots, sur la même feuille", async () => {
    renderWithClient(<StatementView kind="supplier" personId="f1" />);
    const sheet = within(await screen.findByTestId("statement-sheet"));
    expect(sheet.getByText("RELEVÉ FOURNISSEUR")).toBeInTheDocument();
    expect(sheet.getByText("Fournisseur")).toBeInTheDocument();
    expect(sheet.getByText("Grossiste Diop")).toBeInTheDocument();
    expect(sheet.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Date",
      "Opération",
      "Livré",
      "Payé",
      "Reste",
    ]);
    expect(sheet.getAllByText("Reste à payer au 07/12/2026")).toHaveLength(2);
    expect(sheet.getByText("Document interne")).toBeInTheDocument();
  });
});
