import { screen } from "@testing-library/react";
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
    await userEvent.click(screen.getByRole("button", { name: "Courant" }));
    expect(screen.getByRole("button", { name: "Courant" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(api.PATCH).toHaveBeenCalledWith(
      "/api/v1/expense-categories/{category_id}",
      expect.objectContaining({ body: { name: "Électricité", icon: "zap" } }),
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

  it("un type caché le dit en mots", () => {
    renderWithClient(
      <ExpenseCategoriesDialog
        open
        onOpenChange={() => {}}
        categories={[type("b", "Loyer", { has_expenses: true, hidden: true })]}
      />,
    );
    expect(screen.getByText("Caché")).toBeInTheDocument();
    expect(screen.getByText(/il ne paraît plus dans « Pour quoi \? »/)).toBeInTheDocument();
  });
});
