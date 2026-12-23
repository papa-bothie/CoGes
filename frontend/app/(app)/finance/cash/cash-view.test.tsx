import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import type { Schemas } from "@/lib/api/schema";
import { renderWithClient } from "@/test/render";

import { CashView } from "./cash-view";

let params = new URLSearchParams();
const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/finance/cash",
  useSearchParams: () => params,
}));
vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: undefined }),
}));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => true }));
vi.mock("@/components/pdf-export", () => ({
  AccountantExports: ({ periodLabel }: { periodLabel?: string }) => (
    <p data-testid="pdf">{periodLabel}</p>
  ),
}));
vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const line = (id: string, at: string, amount: string): Schemas["CashJournalLine"] => ({
  payment_id: id,
  kind: "expense",
  paid_at: at,
  method: "cash",
  signed_amount: amount,
  cancelled: false,
  is_reversal: false,
  reversal_of: null,
  cancel_reason: null,
  document_no: null,
  sale_id: null,
  party_name: null,
  expense_label: `Dépense ${id}`,
  correction: false,
});

function journal(
  from: string,
  to: string,
  lines: Schemas["CashJournalLine"][],
  page = 1,
  total = lines.length,
): Schemas["CashJournal"] {
  return {
    day: from,
    period_from: from,
    period_to: to,
    cash_in: "0.00",
    cash_out: "3000.00",
    net_cash: "-3000.00",
    by_method: [],
    days: [
      { day: "2026-12-22", cash_in: "0.00", cash_out: "1000.00", net_cash: "-1000.00" },
      { day: "2026-12-21", cash_in: "0.00", cash_out: "2000.00", net_cash: "-2000.00" },
    ],
    lines,
    page,
    page_size: 50,
    total_lines: total,
    truncated: page * 50 < total,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-22T12:00:00Z")); // un mardi à Dakar
  params = new URLSearchParams();
  replace.mockClear();
  vi.mocked(api.GET).mockReset();
});
afterEach(() => vi.useRealTimers());

const lastQuery = () =>
  (
    vi.mocked(api.GET).mock.calls.at(-1)?.[1] as unknown as {
      params: { query: Record<string, unknown> };
    }
  ).params.query;

describe("Entrées et sorties par période", () => {
  it("un jour par défaut : aujourd'hui, sans ‹ › vers demain", async () => {
    vi.mocked(api.GET).mockResolvedValue(
      journal("2026-12-22", "2026-12-22", [line("a", "2026-12-22T09:00:00Z", "-1000.00")]) as never,
    );
    renderWithClient(<CashView />);
    expect(await screen.findByRole("list", { name: "Entrées et sorties du jour" })).toBeVisible();
    expect(lastQuery()).toMatchObject({ from: "2026-12-22", to: "2026-12-22", page: 1 });
    expect(screen.getByText("Aujourd'hui", { selector: "p[aria-live]" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Jour d'après" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Jour", pressed: true })).toBeVisible();
  });

  it("une semaine : les lignes groupées par jour avec le total du jour", async () => {
    params = new URLSearchParams("period=week");
    vi.mocked(api.GET).mockResolvedValue(
      journal("2026-12-21", "2026-12-22", [
        line("a", "2026-12-22T09:00:00Z", "-1000.00"),
        line("b", "2026-12-21T23:30:00Z", "-2000.00"),
      ]) as never,
    );
    renderWithClient(<CashView />);
    const today = await screen.findByRole("list", { name: "Entrées et sorties : Aujourd'hui" });
    expect(within(today).getByText(/Dépense a$/)).toBeVisible();
    const yesterday = screen.getByRole("list", { name: "Entrées et sorties : Hier" });
    expect(within(yesterday).getByText(/Dépense b$/)).toBeVisible();
    expect(screen.getByRole("heading", { name: /Hier.*Sorti 2\s000\sF/ })).toBeVisible();
    expect(
      screen.getByText("Semaine du 21 au 27 décembre", { selector: "p[aria-live]" }),
    ).toBeVisible();
    expect(lastQuery()).toMatchObject({ from: "2026-12-21", to: "2026-12-22" });
    expect(screen.getByTestId("pdf")).toHaveTextContent("Semaine du 21 au 27 décembre");
  });

  it("‹ passe à la semaine d'avant, « Mois » garde la date", async () => {
    params = new URLSearchParams("period=week");
    vi.mocked(api.GET).mockResolvedValue(journal("2026-12-21", "2026-12-22", []) as never);
    renderWithClient(<CashView />);
    const user = userEvent.setup();
    await screen.findByText("Aucune entrée ni sortie sur cette période.");
    expect(screen.getByRole("button", { name: "Semaine d'après" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Semaine d'avant" }));
    expect(replace).toHaveBeenLastCalledWith(
      expect.stringMatching(/period=week&date=2026-12-14/),
      expect.anything(),
    );
    await user.click(screen.getByRole("button", { name: "Mois" }));
    expect(replace).toHaveBeenLastCalledWith(
      expect.stringMatching(/period=month(?!&date)/),
      expect.anything(),
    );
  });

  it("l'ancien lien ?day= montre ce jour-là", async () => {
    params = new URLSearchParams("day=2026-12-15");
    vi.mocked(api.GET).mockResolvedValue(journal("2026-12-15", "2026-12-15", []) as never);
    renderWithClient(<CashView />);
    expect(
      await screen.findByText("Mardi 15 décembre", { selector: "p[aria-live]" }),
    ).toBeVisible();
    expect(lastQuery()).toMatchObject({ from: "2026-12-15", to: "2026-12-15" });
    expect(screen.getByRole("button", { name: "Jour d'après" })).toBeEnabled();
  });

  it("les lignes suivantes viennent page par page", async () => {
    params = new URLSearchParams("period=month");
    const many = Array.from({ length: 50 }, (_, index) =>
      line(`l${index}`, "2026-12-20T10:00:00Z", "-10.00"),
    );
    vi.mocked(api.GET)
      .mockResolvedValueOnce(journal("2026-12-01", "2026-12-22", many, 1, 52) as never)
      .mockResolvedValueOnce(
        journal(
          "2026-12-01",
          "2026-12-22",
          [
            line("z1", "2026-12-02T10:00:00Z", "-5.00"),
            line("z2", "2026-12-01T10:00:00Z", "-5.00"),
          ],
          2,
          52,
        ) as never,
      );
    renderWithClient(<CashView />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Voir 2 lignes de plus" }));
    expect(await screen.findByText(/Dépense z2$/)).toBeVisible();
    expect(lastQuery()).toMatchObject({ page: 2 });
    expect(screen.queryByRole("button", { name: /de plus/ })).toBeNull();
  });
});
