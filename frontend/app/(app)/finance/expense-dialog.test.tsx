import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { ExpenseDialog } from "./expense-dialog";

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: undefined }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => true,
  Can: ({ children }: { children: unknown }) => children,
}));
vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

function type(id: string, name: string, uses = 0, day = 1): Schemas["ExpenseCategoryRead"] {
  return {
    id,
    name,
    kind: "fixed",
    icon: null,
    hidden: false,
    uses_90d: uses,
    has_expenses: uses > 0,
    created_at: `2026-12-0${day}T10:00:00Z`,
  };
}

function serve(items: Schemas["ExpenseCategoryRead"][]) {
  vi.mocked(api.GET).mockResolvedValue({
    items,
    total: items.length,
    page: 1,
    page_size: 100,
  } as never);
}

async function tap(keys: string[]) {
  for (const key of keys) await userEvent.click(screen.getByRole("button", { name: key }));
}

describe("Nouvelle dépense (ADR 0151)", { timeout: 20_000 }, () => {
  beforeEach(() => {
    vi.mocked(api.POST).mockReset();
    vi.mocked(api.POST).mockResolvedValue({ id: "e1" } as never);
  });

  it("le bouton dit le montant, la note part, le type et le moyen restent", async () => {
    serve([type("loyer", "Loyer"), type("elec", "Électricité", 0, 2)]);
    renderWithClient(<ExpenseDialog open onOpenChange={() => {}} />);

    const idle = await screen.findByRole("button", { name: "Enregistrer la dépense" });
    expect(idle).toBeDisabled();
    expect(screen.getByText("Choisissez pour quoi.")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("radio", { name: "Électricité" }));
    expect(screen.getByText("Tapez le montant.")).toBeInTheDocument();
    await tap(["1", "5", "000"]);
    await userEvent.click(screen.getByRole("button", { name: "Orange Money" }));
    await userEvent.type(screen.getByLabelText("Note (facultatif)"), "Facture novembre");
    expect(screen.getByText("16 / 120")).toBeInTheDocument();

    const save = screen.getByRole("button", { name: /^Enregistrer 15\s000\sF$/ });
    await userEvent.click(save);

    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/expenses",
      expect.objectContaining({
        body: expect.objectContaining({
          category_id: "elec",
          label: "Électricité",
          note: "Facture novembre",
          amount: "15000",
          payment: expect.objectContaining({ method: "orange_money" }),
        }),
      }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      /Dépense de 15\s000\sF enregistrée \(Électricité\)/,
    );
    expect(screen.getByLabelText("Note (facultatif)")).toHaveValue("");
    expect(screen.getByRole("radio", { name: "Électricité" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Orange Money" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Enregistrer la dépense" })).toBeDisabled();
  });

  it("au-delà de 4 types : 4 tuiles et « Autre type »", async () => {
    serve([
      type("a", "Loyer", 1, 1),
      type("b", "Courant", 9, 2),
      type("c", "Eau", 3, 3),
      type("d", "Taxi", 7, 4),
      type("e", "Salaires", 5, 5),
      type("f", "Repas", 0, 6),
    ]);
    renderWithClient(<ExpenseDialog open onOpenChange={() => {}} />);
    await screen.findByRole("radio", { name: "Courant" });
    expect(screen.getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "Courant",
      "Taxi",
      "Salaires",
      "Eau",
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Autre type" }));
    await userEvent.click(screen.getByRole("option", { name: "Repas" }));
    expect(screen.getByRole("button", { name: "Autre type : Repas" })).toBeInTheDocument();
    expect(screen.queryByText("Choisissez pour quoi.")).not.toBeInTheDocument();
  });

  it("formulaire compact : tuiles d'une ligne, pavé masqué sur téléphone, bouton de 56 px", async () => {
    serve([type("loyer", "Loyer"), type("elec", "Électricité", 0, 2)]);
    renderWithClient(<ExpenseDialog open onOpenChange={() => {}} />);
    const tile = await screen.findByRole("radio", { name: "Électricité" });
    // Icône et nom sur une ligne, 48 px de haut (cible tactile tenue).
    expect(tile).toHaveClass("min-h-cible");
    expect(tile).not.toHaveClass("flex-col");
    // Un seul champ montant au clavier numérique ; le pavé reste pour la souris.
    expect(screen.getByLabelText("Combien ?")).toHaveAttribute("inputmode", "numeric");
    expect(screen.getByRole("group", { name: labels.kit.numericPad })).toHaveClass("max-sm:hidden");
    expect(screen.getByRole("button", { name: "Enregistrer la dépense" })).toHaveClass("min-h-14");
    // Le compteur de la note est sur la ligne de son libellé.
    expect(screen.getByText("0 / 120").parentElement).toContainElement(
      screen.getByText("Note (facultatif)"),
    );
  });

  it("« + Nouveau type » le crée et le choisit sur place", async () => {
    serve([type("loyer", "Loyer")]);
    vi.mocked(api.POST).mockResolvedValueOnce(type("gaz", "Gaz", 0, 3) as never);
    renderWithClient(<ExpenseDialog open onOpenChange={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "+ Nouveau type" }));
    await userEvent.type(screen.getByLabelText("Nom du nouveau type"), "Gaz");
    await userEvent.click(screen.getByRole("button", { name: "Ajouter ce type" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/expense-categories",
      expect.objectContaining({ body: { name: "Gaz", kind: "variable" } }),
    );
    await waitFor(() => expect(screen.getByRole("radio", { name: "Gaz" })).toBeChecked());
  });
});
