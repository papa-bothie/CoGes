import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { PriceEditor } from "./price-editor";

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));
vi.mock("@/lib/api/client", () => ({
  api: { POST: vi.fn(async () => ({})) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const text = (value: string | null) => (value ?? "").replace(/[\u202f\u00a0]/g, " ");
const product = { id: "riz", unit: "sac", unit_price: "1000.00", cost_price: "500.0000" };
const line = {
  qty_on_hand: "38.000",
  avg_cost: "500.0000",
  stock_value: "19000.00",
  cost_pending: false,
  locations: [
    { kind: "store", qty_on_hand: "8.000" },
    { kind: "reserve", qty_on_hand: "30.000" },
  ],
};

function open(patch: object = {}) {
  const onDone = vi.fn();
  const props = { product, line, stockReady: true, hasReserve: true, withCost: true, ...patch };
  renderWithClient(
    <PriceEditor {...(props as unknown as ComponentProps<typeof PriceEditor>)} onDone={onDone} />,
  );
  return onDone;
}
const sent = () =>
  vi.mocked(api.POST).mock.calls.map(
    (call) =>
      call[1] as never as {
        body: Record<string, unknown>;
        headers?: Record<string, string>;
      },
  );

async function type(label: string, value: string) {
  const field = screen.getByLabelText(label);
  await userEvent.clear(field);
  if (value) await userEvent.type(field, value);
}
const save = () => userEvent.click(screen.getByRole("button", { name: "Enregistrer" }));

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  vi.mocked(toast.success).mockClear();
});

describe("Changer les prix (ADR 0156)", () => {
  it("annonce l'effet sur le stock, puis envoie après « Confirmer »", async () => {
    const onDone = open();
    await type("Prix d'achat (F)", "600");
    await save();
    const dialog = await screen.findByRole("dialog");
    expect(text(dialog.textContent)).toContain(
      "Le stock en place (38 sacs : 8 en boutique, 30 au dépôt) sera compté à 600 F au lieu de 500 F.",
    );
    expect(text(dialog.textContent)).toContain("Valeur du stock : 19 000 F → 22 800 F.");
    expect(dialog).toHaveTextContent("Les ventes déjà faites ne changent pas.");
    expect(api.POST).not.toHaveBeenCalled();

    await userEvent.click(
      within(dialog).getByRole("button", { name: "Nouveau prix du fournisseur" }),
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirmer" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(sent()).toHaveLength(1);
    expect(sent()[0]!.body).toEqual({
      unit_price: "1000",
      cost_price: "600",
      cost_reason: "supplier_price",
    });
    expect(sent()[0]!.headers).toHaveProperty("Idempotency-Key");
    expect(text(vi.mocked(toast.success).mock.calls[0]![0] as string)).toBe(
      "Prix d'achat changé. Le stock est maintenant compté à 600 F.",
    );
  });

  it("n'écrit rien après « Annuler »", async () => {
    const onDone = open();
    await type("Prix d'achat (F)", "600");
    await save();
    await userEvent.click(await screen.findByRole("button", { name: "Annuler" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.POST).not.toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("garde la clé quand le même envoi est relancé après une coupure", async () => {
    vi.mocked(api.POST).mockRejectedValueOnce(new Error("coupure"));
    const onDone = open();
    await type("Prix d'achat (F)", "600");
    await save();
    const confirm = await screen.findByRole("button", { name: "Confirmer" });
    await userEvent.click(confirm);
    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(sent()[0]!.headers).toEqual(sent()[1]!.headers);
  });

  it("ne demande rien pour le prix de vente seul, et garde le prix d'achat exact", async () => {
    open({ product: { ...product, cost_price: "412.5000" }, hasReserve: false });
    await type("Prix de vente (F)", "1200");
    await save();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]!.body).toEqual({ unit_price: "1200", cost_price: "412.5000" });
    expect(toast.success).toHaveBeenCalledWith("Prix enregistrés.");
  });

  it("change le prix seul quand il n'y a pas de stock", async () => {
    open({ line: { ...line, qty_on_hand: "0.000", stock_value: "0.00" } });
    await type("Prix d'achat (F)", "600");
    await save();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("attend le stock avant d'accepter un nouveau prix d'achat", async () => {
    open({ line: undefined, stockReady: false });
    await type("Prix d'achat (F)", "600");
    expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
  });

  it("propose de recompter un stock resté à l'ancien prix", async () => {
    open({ product: { ...product, cost_price: "600.0000" } });
    expect(screen.getByText(/Le stock est compté à 500/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: /Compter le stock à 600/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]!.body).toEqual({
      unit_price: "1000",
      cost_price: "600.0000",
      revalue_stock: true,
    });
  });

  it("sans le droit de voir les coûts : le prix de vente seul", async () => {
    open({ withCost: false });
    expect(screen.queryByLabelText("Prix d'achat (F)")).toBeNull();
    await type("Prix de vente (F)", "1200");
    await save();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]!.body).toEqual({ unit_price: "1200" });
  });
});
