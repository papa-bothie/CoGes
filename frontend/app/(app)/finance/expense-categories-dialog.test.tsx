import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { Schemas } from "@/lib/api/schema";
import { renderWithClient } from "@/test/render";

import { ExpenseCategoriesDialog } from "./expense-categories-dialog";

vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => true,
  Can: ({ children }: { children: unknown }) => children,
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(),
    POST: vi.fn(async () => ({})),
    PATCH: vi.fn(async () => ({})),
    DELETE: vi.fn(async () => ({})),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

function type(id: string, name: string, extra: Partial<Schemas["ExpenseCategoryRead"]> = {}) {
  return {
    id,
    name,
    kind: "fixed",
    icon: null,
    hidden: false,
    uses_90d: 0,
    has_expenses: false,
    created_at: "2026-12-01T10:00:00Z",
    ...extra,
  } as Schemas["ExpenseCategoryRead"];
}

describe("Gérer les types de dépenses (ADR 0151)", { timeout: 15_000 }, () => {
  beforeEach(() => vi.clearAllMocks());

  it("renommer et choisir l'icône", async () => {
    renderWithClient(
      <ExpenseCategoriesDialog open onOpenChange={() => {}} categories={[type("a", "Courant")]} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Modifier Courant" }));
    const name = screen.getByLabelText("Nouveau nom");
    await userEvent.clear(name);
    await userEvent.type(name, "Électricité");
    // Le nom propose l'icône de départ ; on en choisit une autre dans la grille de quinze.
    const grid = screen.getByRole("group", { name: "Icône" });
    expect(within(grid).getAllByRole("button")).toHaveLength(15);
    expect(within(grid).getByRole("button", { name: "Électricité" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await userEvent.click(within(grid).getByRole("button", { name: "Banque" }));
    expect(within(grid).getByRole("button", { name: "Banque" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(api.PATCH).toHaveBeenCalledWith(
      "/api/v1/expense-categories/{category_id}",
      expect.objectContaining({ body: { name: "Électricité", icon: "landmark" } }),
    );
  });

  it("sans dépense : « Retirer » avec « Annuler » ; avec dépenses : « Cacher » seulement", async () => {
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[type("a", "Gaz"), type("b", "Loyer", { has_expenses: true })]}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Modifier Loyer" }));
    expect(screen.queryByRole("button", { name: "Retirer" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cacher" }));
    expect(api.PATCH).toHaveBeenCalledWith(
      "/api/v1/expense-categories/{category_id}",
      expect.objectContaining({ body: { hidden: true } }),
    );

    await userEvent.click(screen.getByRole("button", { name: "Modifier Gaz" }));
    await userEvent.click(screen.getByRole("button", { name: "Retirer" }));
    expect(api.DELETE).toHaveBeenCalled();
    expect(await screen.findByRole("status")).toHaveTextContent("Gaz retiré");
    await userEvent.click(screen.getByRole("button", { name: "Annuler" }));
    await vi.waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith(
        "/api/v1/expense-categories/{category_id}/restore",
        expect.anything(),
      ),
    );
  });

  it("un type caché le dit en mots", async () => {
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[type("b", "Loyer", { has_expenses: true, hidden: true })]}
      />,
    );
    expect(screen.getByText("Caché")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Modifier Loyer" }));
    expect(screen.getByText(/il ne paraît plus dans « Pour quoi \? »/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remontrer" })).toBeInTheDocument();
  });

  it("une ligne par type, par ordre alphabétique, « Autre » en dernier", () => {
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[
          type("a", "Transport", { kind: "variable" }),
          type("b", "Autre"),
          type("c", "Électricité"),
          type("d", "Loyer"),
        ]}
      />,
    );
    const rows = within(screen.getByRole("list", { name: "Types de dépense" })).getAllByRole(
      "listitem",
    );
    expect(rows.map((row) => row.textContent)).toEqual([
      "ÉlectricitéFixe",
      "LoyerFixe",
      "TransportVariable",
      "AutreFixe",
    ]);
    const pencil = screen.getByRole("button", { name: "Modifier Loyer" });
    expect(pencil).toHaveClass("size-12");
    expect(pencil.closest("div")).toHaveClass("min-h-14");
  });

  it("l'ajout est en haut, sur une ligne : nom, « Ajouter », puis fixe ou variable", async () => {
    const created = type("n", "Frais bancaires", { kind: "variable", icon: "landmark" });
    vi.mocked(api.POST).mockResolvedValueOnce(created as never);
    const onCreated = vi.fn();
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[type("a", "Loyer")]}
        onCreated={onCreated}
      />,
    );
    const field = screen.getByRole("textbox", { name: "Nouveau type" });
    const add = screen.getByRole("button", { name: "Ajouter" });
    expect(field.parentElement).toContainElement(add);
    expect(field).toHaveClass("min-h-cible");
    // « Elle revient » a disparu : une phrase dit ce que veulent fixe et variable.
    expect(screen.queryByText("Elle revient")).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Fixe : revient chaque mois, comme le loyer. Variable : change d'un mois à l'autre.",
      ),
    ).toBeInTheDocument();
    // La grille d'icônes s'ouvre au premier nom tapé, avec l'icône que le nom suggère.
    expect(screen.queryByRole("group", { name: "Icône" })).not.toBeInTheDocument();
    await userEvent.type(field, "Frais bancaires");
    expect(screen.getByRole("button", { name: "Banque" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(
      within(add.closest("form") as HTMLElement).getByRole("radio", { name: "Variable" }),
    );
    await userEvent.click(add);

    expect(api.POST).toHaveBeenCalledWith("/api/v1/expense-categories", {
      body: { name: "Frais bancaires", kind: "variable", icon: "landmark" },
    });
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledWith(created));
    expect(screen.getByRole("status")).toHaveTextContent("Type de dépense ajouté.");
    expect(
      within(screen.getByRole("list", { name: "Types de dépense" })).getByText("Frais bancaires"),
    ).toBeInTheDocument();
    expect(field).toHaveValue("");
  });

  it("au crayon : fixe ou variable tant que le type n'a pas de dépense", async () => {
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[type("a", "Gaz"), type("b", "Loyer", { has_expenses: true })]}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Modifier Loyer" }));
    expect(screen.getByText("Ce type a des dépenses : il reste comme il est.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Modifier Loyer" }));

    const gaz = screen.getByRole("button", { name: "Modifier Gaz" });
    await userEvent.click(gaz);
    const row = gaz.closest("li") as HTMLElement;
    await userEvent.click(within(row).getByRole("radio", { name: "Variable" }));
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(api.PATCH).toHaveBeenCalledWith(
      "/api/v1/expense-categories/{category_id}",
      expect.objectContaining({ body: { name: "Gaz", icon: "ellipsis", kind: "variable" } }),
    );
  });
});
