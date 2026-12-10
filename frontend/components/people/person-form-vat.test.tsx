import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { PersonForm } from "./person-form";

const me = vi.hoisted(() => ({
  mode: "business" as "none" | "all" | "business",
  canUpdate: true,
}));

vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { company: { tax_mode: me.mode } } }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => me.canUpdate,
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(),
    POST: vi.fn(async (_path: string, init?: { body: { name: string } }) => ({
      id: "p1",
      ...init?.body,
    })),
    PATCH: vi.fn(),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  me.mode = "business";
  me.canUpdate = true;
});

const BOX = "Facturer avec TVA (client entreprise)";

describe("Fiche client : TVA par client entreprise (ADR 0147)", { timeout: 15_000 }, () => {
  it("coche la case et envoie le NINEA et le RC", async () => {
    renderWithClient(<PersonForm kind="customer" />);
    await userEvent.type(screen.getByLabelText("Nom du client"), "Sénégal Matériaux SARL");
    await userEvent.click(screen.getByRole("checkbox", { name: (name) => name.includes(BOX) }));
    await userEvent.type(screen.getByLabelText("NINEA du client (facultatif)"), "0012345 2G3");
    await userEvent.type(
      screen.getByLabelText("Registre du commerce du client (facultatif)"),
      "SN-DKR-2024-B-1",
    );
    await userEvent.click(screen.getByRole("button", { name: /Enregistr/ }));
    expect(api.POST).toHaveBeenCalledWith("/api/v1/customers", {
      body: {
        name: "Sénégal Matériaux SARL",
        phone: null,
        vat_liable: true,
        ninea: "0012345 2G3",
        trade_register: "SN-DKR-2024-B-1",
      },
    });
  });

  it.each(["none", "all"] as const)("absente en mode « %s »", (mode) => {
    me.mode = mode;
    renderWithClient(<PersonForm kind="customer" />);
    expect(screen.queryByText(BOX)).not.toBeInTheDocument();
  });

  it("absente pour qui ne peut pas modifier un client", () => {
    me.canUpdate = false;
    renderWithClient(<PersonForm kind="customer" />);
    expect(screen.queryByText(BOX)).not.toBeInTheDocument();
  });

  it("jamais pour un fournisseur", () => {
    renderWithClient(<PersonForm kind="supplier" />);
    expect(screen.queryByText(BOX)).not.toBeInTheDocument();
  });
});
