import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { draftKey, writeDraft } from "@/lib/drafts";
import type { Schemas } from "@/lib/api/schema";
import { renderWithClient } from "@/test/render";

import { SettleScreen } from "./settle-screen";

const invoice = (
  id: string,
  saleNo: string,
  sale: string,
  principal: string,
  balance: string,
  date: string,
  overdue: number | null,
  due: string | null = null,
) =>
  ({
    debt_id: id,
    sale_id: sale,
    sale_no: saleNo,
    invoice_date: date,
    principal,
    amount_paid: (Number(principal) - Number(balance)).toFixed(2),
    balance,
    due_date: due,
    overdue_days: overdue,
  }) as Schemas["OpenInvoiceRow"];

// Dans l'ordre du serveur : la plus en retard d'abord, puis la plus ancienne.
const INVOICES = {
  items: [
    invoice(
      "d1",
      "V-000042",
      "s1",
      "30000.00",
      "15000.00",
      "2026-09-24T10:15:00Z",
      12,
      "2026-09-26",
    ),
    invoice(
      "d2",
      "V-000057",
      "s2",
      "12500.00",
      "10000.00",
      "2026-10-01T09:00:00Z",
      null,
      "2026-12-15",
    ),
  ],
  balance_total: "25000.00",
};
const PEOPLE = {
  items: [
    {
      id: "awa",
      name: "Awa Diop",
      phone: null,
      owed: "4000.00",
      owed_since: "2026-10-05T10:00:00Z",
      due_date: null,
      last_seen_at: null,
      overdue_days: null,
    },
    {
      id: "moussa",
      name: "Moussa Fall",
      phone: "76 220 15 90",
      owed: "25000.00",
      owed_since: "2026-09-24T10:15:00Z",
      due_date: "2026-09-26",
      last_seen_at: null,
      overdue_days: 12,
    },
  ],
  page: 1,
  page_size: 100,
  total: 2,
  owing_count: 2,
  owed_total: "29000.00",
  customer_count: 15,
  supplier_count: 5,
};
const SUPPLIERS = {
  ...PEOPLE,
  items: [
    {
      id: "diop",
      name: "Grossiste Diop",
      phone: null,
      owed: "26000.00",
      owed_since: "2026-09-20T10:00:00Z",
      due_date: "2026-09-26",
      last_seen_at: null,
      overdue_days: 12,
    },
  ],
  total: 1,
  owing_count: 1,
  owed_total: "26000.00",
};
const DELIVERIES = {
  items: [
    {
      debt_id: "l1",
      delivered_at: "2026-09-20T10:00:00Z",
      product_names: ["Riz brisé 25 kg", "Huile Dinor 1 L"],
      line_count: 2,
      principal: "19000.00",
      amount_paid: "5000.00",
      balance: "14000.00",
      due_date: "2026-09-26",
      overdue_days: 12,
    },
    {
      debt_id: "l2",
      delivered_at: "2026-10-02T10:00:00Z",
      product_names: ["Sucre"],
      line_count: 1,
      principal: "12000.00",
      amount_paid: "0.00",
      balance: "12000.00",
      due_date: null,
      overdue_days: null,
    },
  ],
  balance_total: "26000.00",
};
const SALES = {
  items: [
    { sale_id: "s1", item_names: ["Riz brisé 25 kg", "Huile Dinor 1 L", "Sucre"] },
    { sale_id: "s2", item_names: ["Lait en poudre", "Café Touba"] },
  ],
};

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
let me: { company: { id: string }; user: { id: string } } | undefined;
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  // Sans identité, aucun brouillon n'est lu ni écrit (ADR 0101).
  useMe: () => ({ data: me }),
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) =>
      path === "/api/v1/analytics/customers"
        ? PEOPLE
        : path === "/api/v1/analytics/customers/{customer_id}/open-invoices"
          ? INVOICES
          : path === "/api/v1/analytics/suppliers"
            ? SUPPLIERS
            : path === "/api/v1/analytics/suppliers/{supplier_id}/open-deliveries"
              ? DELIVERIES
              : SALES,
    ),
    POST: vi.fn(async () => ({ id: "p1" })),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  me = undefined;
  window.localStorage.clear();
});

const AMOUNT = "Combien il paie ?";
// Clé d'idempotence gardée par un brouillon (un UUID de test, pas un secret).
const DRAFT_IDEM = crypto.randomUUID();

describe("Encaisser une dette (écran 18)", { timeout: 15_000 }, () => {
  it("choisit la plus vieille dette, répartit et annonce ce qui reste", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    // Moussa Fall est en retard de 12 jours : il est choisi d'office, en tête.
    expect(await screen.findByRole("heading", { name: "Moussa Fall" })).toBeInTheDocument();
    expect(screen.getAllByText("12 jours de retard")[0]).toBeInTheDocument();
    expect(await screen.findByText("Riz, huile, sucre")).toBeInTheDocument();
    expect(screen.getByText("Lait, café")).toBeInTheDocument();
    expect(screen.getByText("Facture n° 42")).toBeInTheDocument();
    expect(screen.getByText("en retard de 12 jours")).toBeInTheDocument();
    expect(screen.getByText("à payer le 15 décembre")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Régler Facture n° 42" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Régler Facture n° 57" })).toBeChecked();

    const submit = screen.getByRole("button", { name: /^Encaisser/ });
    expect(submit).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: /^Tout : 25\s000\sF$/ }));
    expect(screen.getByText("Il ne devra plus rien")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Effacer le dernier chiffre"));
    await userEvent.click(screen.getByLabelText("Effacer le dernier chiffre"));
    await userEvent.click(screen.getByLabelText("Effacer le dernier chiffre"));
    await userEvent.click(screen.getByRole("button", { name: "000" }));
    await userEvent.click(screen.getByRole("button", { name: "Wave" }));
    expect(screen.getByLabelText("Combien il paie ?")).toHaveValue("25000");

    await userEvent.clear(screen.getByLabelText("Combien il paie ?"));
    await userEvent.type(screen.getByLabelText("Combien il paie ?"), "17500");
    expect(screen.getByText("Il restera 7 500 F à payer")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 17\s500\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: {
          direction: "inflow",
          parts: [{ method: "wave", amount: "17500" }],
          allocations: [
            { debt_id: "d1", amount: "15000" },
            { debt_id: "d2", amount: "2500" },
          ],
        },
      }),
    );
    expect(await screen.findByText("17 500 F reçus. Il reste 7 500 F.")).toBeInTheDocument();
  });

  it("après un échec, garde la saisie et réessaie avec la même clé (ADR 0085)", async () => {
    vi.mocked(api.POST)
      .mockRejectedValueOnce(new ApiError(503, "server_error", "Un souci de notre côté."))
      .mockResolvedValueOnce({ id: "p1" } as never);
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.type(await screen.findByLabelText("Combien il paie ?"), "5000");
    const submit = screen.getByRole("button", { name: /^Encaisser 5\s000\sF$/ });

    await userEvent.click(submit);
    expect(await screen.findByText("Un souci de notre côté.")).toBeInTheDocument();
    // Rien n'est rejoué tout seul : un seul envoi, la saisie est toujours là.
    expect(api.POST).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Combien il paie ?")).toHaveValue("5000");

    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 5\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledTimes(2);
    const keys = vi
      .mocked(api.POST)
      .mock.calls.map(
        (call) => (call[1] as { headers: Record<string, string> }).headers["Idempotency-Key"],
      );
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it("refuse plus que ce qui est dû", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.type(await screen.findByLabelText("Combien il paie ?"), "30000");
    expect(screen.getByText("C’est plus que ce qu’il doit (25 000 F)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();
  });

  it("une facture sur deux : décocher met à jour le montant, seule la cochée est réglée", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.click(await screen.findByRole("checkbox", { name: "Régler Facture n° 42" }));
    expect(screen.getByLabelText(AMOUNT)).toHaveValue("10000");

    await userEvent.clear(screen.getByLabelText(AMOUNT));
    await userEvent.type(screen.getByLabelText(AMOUNT), "4000");
    expect(screen.getByText("reçoit 4 000 F")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 4\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({
          parts: [{ method: "cash", amount: "4000" }],
          allocations: [{ debt_id: "d2", amount: "4000" }],
        }),
      }),
    );
  });

  it("refuse plus que les factures cochées (pas de trop-perçu)", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.click(await screen.findByRole("checkbox", { name: "Régler Facture n° 42" }));
    await userEvent.clear(screen.getByLabelText(AMOUNT));
    await userEvent.type(screen.getByLabelText(AMOUNT), "12000");
    expect(screen.getByText("C’est plus que les factures cochées (10 000 F)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();

    await userEvent.click(screen.getByRole("checkbox", { name: "Régler Facture n° 57" }));
    expect(screen.getByText("Cochez au moins une facture")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();
  });

  it("« Ajuster » : montant facture par facture, somme vérifiée avant l'envoi", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.type(await screen.findByLabelText(AMOUNT), "9000");
    await userEvent.click(screen.getByRole("button", { name: "Ajuster facture par facture" }));
    const first = screen.getByLabelText("Montant pour Facture n° 42");
    const second = screen.getByLabelText("Montant pour Facture n° 57");
    expect(first).toHaveValue("9000");
    await userEvent.clear(first);
    await userEvent.type(first, "3000");
    await userEvent.type(second, "5000");
    expect(
      screen.getByText("Les factures font 8 000 F, pas 9 000 F. Corrigez un montant."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();

    await userEvent.clear(second);
    await userEvent.type(second, "11000");
    expect(screen.getByText("Facture n° 57 : au plus 10 000 F")).toBeInTheDocument();

    await userEvent.clear(second);
    await userEvent.type(second, "6000");
    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 9\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({
          parts: [{ method: "cash", amount: "9000" }],
          allocations: [
            { debt_id: "d1", amount: "3000" },
            { debt_id: "d2", amount: "6000" },
          ],
        }),
      }),
    );
  });

  it("retrouve les factures cochées et les montants ajustés du brouillon (ADR 0101)", async () => {
    me = { company: { id: "c1" }, user: { id: "u1" } };
    writeDraft(
      draftKey({ companyId: "c1", userId: "u1" }, "settle-customer", "moussa"),
      2,
      {
        amount: "7000",
        method: "wave",
        checked: ["d2"],
        adjusted: { d2: "7000" },
        idem: DRAFT_IDEM,
      },
      ["amount", "method", "checked", "adjusted", "idem"],
    );
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    expect(await screen.findByLabelText("Montant pour Facture n° 57")).toHaveValue("7000");
    expect(screen.getByRole("checkbox", { name: "Régler Facture n° 42" })).not.toBeChecked();
    expect(screen.getByLabelText(AMOUNT)).toHaveValue("7000");
    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 7\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({ allocations: [{ debt_id: "d2", amount: "7000" }] }),
        headers: expect.objectContaining({
          "Idempotency-Key": DRAFT_IDEM,
        }),
      }),
    );
  });

  it("encaisse en plusieurs moyens : un seul règlement, la somme exacte exigée", async () => {
    renderWithClient(<SettleScreen kind="customer" />);
    await screen.findByRole("heading", { name: "Moussa Fall" });
    await userEvent.type(await screen.findByLabelText(AMOUNT), "17500");
    await userEvent.click(screen.getByRole("button", { name: "Payer avec plusieurs moyens" }));
    const first = screen.getByLabelText("Montant en Espèces");
    expect(first).toHaveValue("17500");
    await userEvent.clear(first);
    await userEvent.type(first, "5000");
    expect(screen.getByText("Les moyens font 5 000 F, pas 17 500 F")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Encaisser/ })).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: "Ajouter un moyen" }));
    await userEvent.selectOptions(screen.getByLabelText("Moyen 2"), "wave");
    await userEvent.type(screen.getByLabelText("Montant en Wave"), "12500");
    expect(screen.getByText("Tout est couvert")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Encaisser 17\s500\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({
          parts: [
            { method: "cash", amount: "5000" },
            { method: "wave", amount: "12500" },
          ],
        }),
      }),
    );
  });
});

describe("Payer un fournisseur, livraison par livraison (ADR 0144)", { timeout: 15_000 }, () => {
  const PAID = "Combien vous payez ?";

  it("montre ses livraisons, leur retard, et ne paie que la cochée", async () => {
    renderWithClient(<SettleScreen kind="supplier" />);
    expect(await screen.findByRole("heading", { name: "Grossiste Diop" })).toBeInTheDocument();
    expect(screen.getAllByText("12 jours de retard")[0]).toBeInTheDocument();
    expect(await screen.findByText("Ses livraisons à payer")).toBeInTheDocument();
    expect(screen.getByText("en retard de 12 jours")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Payer Livraison : Riz, huile" }));
    expect(screen.getByLabelText(PAID)).toHaveValue("12000");
    await userEvent.click(screen.getByRole("button", { name: /^Payer 12\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({
          direction: "outflow",
          parts: [{ method: "cash", amount: "12000" }],
          allocations: [{ debt_id: "l2", amount: "12000" }],
        }),
      }),
    );
  });

  it("« Ajuster » livraison par livraison, et refuse plus que les cochées", async () => {
    renderWithClient(<SettleScreen kind="supplier" />);
    await screen.findByRole("heading", { name: "Grossiste Diop" });
    await userEvent.type(await screen.findByLabelText(PAID), "9000");
    await userEvent.click(screen.getByRole("button", { name: "Ajuster livraison par livraison" }));
    const first = screen.getByLabelText("Montant pour Livraison : Riz, huile");
    await userEvent.clear(first);
    await userEvent.type(first, "4000");
    await userEvent.type(screen.getByLabelText("Montant pour Livraison : Sucre"), "5000");
    await userEvent.click(screen.getByRole("button", { name: /^Payer 9\s000\sF$/ }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/settlements",
      expect.objectContaining({
        body: expect.objectContaining({
          allocations: [
            { debt_id: "l1", amount: "4000" },
            { debt_id: "l2", amount: "5000" },
          ],
        }),
      }),
    );
  });
});
