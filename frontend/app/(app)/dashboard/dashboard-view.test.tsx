import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { labels } from "@/lib/labels";
import type { Schemas } from "@/lib/api/schema";
import { renderWithClient } from "@/test/render";

import { DashboardView } from "./dashboard-view";

const t = labels.dashboard;

let permissions: string[] = [];
let dashboard: Schemas["Dashboard"];

vi.mock("@/hooks/use-me", () => ({
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
  useMe: () => ({ data: { user: { full_name: "Awa Diop" }, permissions } }),
}));
vi.mock("@/components/dashboard/outbox-lag-banner", () => ({ OutboxLagBanner: () => null }));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) =>
      path === "/api/v1/dashboard" ? dashboard : { items: [], page: 1, page_size: 1, total: 3 },
    ),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const trend = Array.from({ length: 30 }, (_, i) => ({
  day: `2026-11-${String(i + 1).padStart(2, "0")}`,
  net_revenue: "1000.00",
}));

function base(): Schemas["Dashboard"] {
  return {
    today: "2026-11-30",
    month_from: "2026-11-01",
    month_to: "2026-11-30",
    revenue_today: "12000.00",
    revenue_month: "300000.00",
    estimated_margin_month: null,
    unknown_cost_products: null,
    sales_today: 3,
    receivables_open: null,
    receivables_customer_count: null,
    stock_alert_count: 0,
    cash_on_hand: null,
    watch_stock: [],
    watch_debt: null,
    revenue_trend: null,
    recent_sales: [],
    active_alerts: [],
    computed_at: "2026-11-30T10:00:00Z",
    cached: false,
  };
}

/** Les tuiles d'ordinateur (la grille cachée sous 768 px est la seconde copie). */
function tile(label: string) {
  return screen.getAllByText(label)[0]!.closest("a, div")!;
}

beforeEach(() => {
  permissions = ["dashboard:read", "sales:read", "sales:create"];
  dashboard = base();
});

describe("Accueil par rôle (ADR 0146)", () => {
  it("la caisse donnée seule s'affiche sans être un lien", async () => {
    permissions.push("dashboard:cash");
    dashboard = { ...base(), cash_on_hand: "45000.00" };
    renderWithClient(<DashboardView />);
    const cash = (await screen.findAllByText(t.cash))[0]!;
    expect(cash.closest("a")).toBeNull();
    expect(within(cash.parentElement!).getByText("45 000 F")).toBeInTheDocument();
  });

  it("avec « Argent », la caisse mène à l'écran", async () => {
    permissions.push("analytics:read");
    dashboard = { ...base(), cash_on_hand: "45000.00" };
    renderWithClient(<DashboardView />);
    await screen.findAllByText(t.cash);
    expect(tile(t.cash).closest("a")).toHaveAttribute("href", "/finance");
  });

  it("les dettes données seules : chiffre sans lien, et la dette nommée dans « À surveiller »", async () => {
    permissions.push("dashboard:receivables");
    dashboard = {
      ...base(),
      receivables_open: "5000.00",
      receivables_customer_count: 1,
      watch_debt: {
        customer_id: "c1",
        customer_name: "Moussa Fall",
        balance: "5000.00",
        days: 3,
      },
    };
    renderWithClient(<DashboardView />);
    const owed = (await screen.findAllByText(t.receivables))[0]!;
    expect(owed.closest("a")).toBeNull();
    expect(screen.getByText(t.receivablesCount(1))).toBeInTheDocument();
    expect(screen.queryByText(t.receivablesHint(1))).toBeNull();
    expect(screen.getByText("Moussa Fall")).toBeInTheDocument();
  });

  it("aucune tuile vide : un chiffre refusé (null) ne donne pas de tuile", async () => {
    renderWithClient(<DashboardView />);
    await screen.findAllByText(t.revenueToday);
    expect(screen.queryByText(t.cash)).toBeNull();
    expect(screen.queryByText(t.receivables)).toBeNull();
  });

  it("sans le graphique, la carte « À surveiller » reste seule", async () => {
    renderWithClient(<DashboardView />);
    await screen.findAllByText(t.revenueToday);
    expect(screen.queryByText(t.week)).toBeNull();
    expect(screen.getByText(t.watch)).toBeInTheDocument();
  });

  it("avec le graphique, la semaine s'affiche", async () => {
    permissions.push("dashboard:trend");
    dashboard = { ...base(), revenue_trend: trend };
    renderWithClient(<DashboardView />);
    expect(await screen.findByText(t.week)).toBeInTheDocument();
  });
});
