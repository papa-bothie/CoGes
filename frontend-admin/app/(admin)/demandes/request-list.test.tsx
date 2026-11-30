import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { SignupRequestPage, SignupStats } from "@/lib/api/schema";

import { RequestList } from "./request-list";

const GET = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  api: { GET: (...args: unknown[]) => GET(...args) },
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/demandes",
  useSearchParams: () => new URLSearchParams(),
}));

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) });

function stats(overrides: Partial<SignupStats> = {}): SignupStats {
  return {
    received_email: 0,
    received_team: 0,
    activated_by_link: 0,
    activated_by_team: 0,
    rejected: 0,
    abandoned: 0,
    pending_team: 0,
    pending_email: 0,
    average_hours_to_activation: null,
    smtp_configured: true,
    alert_email_configured: true,
    ...overrides,
  };
}

const EMPTY: SignupRequestPage = {
  items: [],
  total: 0,
  page: 1,
  page_size: 20,
  team_queue: 0,
  smtp_configured: true,
  alert_email_configured: true,
};

function serve(stat: SignupStats) {
  GET.mockImplementation((path: unknown) =>
    Promise.resolve(ok(String(path).endsWith("/stats") ? stat : EMPTY)),
  );
}

beforeEach(() => GET.mockReset());

describe("Demandes : adresse de l'équipe (ADR 0118)", () => {
  it("un bandeau quand COGES_PLATFORM_ALERT_EMAIL manque", async () => {
    serve(stats({ alert_email_configured: false }));
    render(<RequestList />);
    expect(await screen.findByText(/Aucune adresse d.équipe n.est configurée/)).toBeVisible();
  });

  it("aucun bandeau quand l'adresse est posée", async () => {
    serve(stats());
    render(<RequestList />);
    await screen.findByText("Sur les 30 derniers jours");
    expect(screen.queryByText(/Aucune adresse d.équipe/)).toBeNull();
  });
});
