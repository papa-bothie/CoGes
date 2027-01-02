import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PlatformUsage } from "@/lib/api/schema";

import { Consumption } from "./consumption";

const MO = 1024 ** 2;
const LATEST: NonNullable<PlatformUsage["latest"]> = {
  day: "2027-01-02",
  measured_at: "2027-01-02T07:00:00Z",
  cloudinary: {
    state: "ok",
    percent: "82.40",
    basis: "transformations",
    used: "20600.00",
    limit: "25000.00",
    as_of: "2027-01-01",
  },
  database_bytes: 470 * MO,
  largest_tables: [{ name: "audit_logs", size_bytes: 210 * MO }],
  disk: { total_bytes: 40_960 * MO, free_bytes: 24_576 * MO, percent: 40 },
};
const FULL: PlatformUsage = {
  latest: LATEST,
  months: [
    { day: "2026-12-04", database_bytes: 380 * MO },
    { day: "2027-01-01", database_bytes: 465 * MO },
  ],
  alerts: [
    {
      key: "cloudinary",
      detail: "Photos (Cloudinary) : 82 % de la limite (transformations d'images).",
      opened_at: "2027-01-02T07:00:00Z",
      last_notified_at: null,
    },
  ],
  email_missing: null,
  cloudinary_threshold: 80,
  disk_threshold: 85,
};

const answer = vi.hoisted(() => ({ value: null as unknown }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  api: {
    GET: async () => ({ data: answer.value, response: new Response(null, { status: 200 }) }),
  },
}));

beforeEach(() => {
  answer.value = FULL;
});

const card = async (term: string) => (await screen.findByText(term)).closest("div")!;

describe("consommation", () => {
  it("dit chaque chiffre avec sa date", async () => {
    render(<Consumption />);
    const photos = await card("Photos (Cloudinary)");
    expect(photos).toHaveTextContent("82 %");
    expect(photos).toHaveTextContent("Seuil dépassé");
    expect(photos).toHaveTextContent(/20\s600 sur 25\s000/);
    expect(photos).toHaveTextContent("sur 30 jours");
    expect(photos).toHaveTextContent("Chiffres du 01/01/2027");
    expect(await card("Base de données")).toHaveTextContent(/470\sMo.*02\/01\/2027/);
    const disk = await card("Disque du serveur");
    expect(disk).toHaveTextContent(/40 %.*24\sGo libres sur 40\sGo/);
    expect(disk).not.toHaveTextContent("Seuil dépassé");
  });

  it("donne la taille de la base mois par mois, la plus récente d'abord", async () => {
    render(<Consumption />);
    const table = await screen.findByRole("table", { name: /premier relevé de chaque mois/ });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => row.textContent?.replace(/\s/g, " "))).toEqual([
      "01/01/2027465 Mo",
      "04/12/2026380 Mo",
    ]);
  });

  it("montre les alertes en cours", async () => {
    render(<Consumption />);
    expect(await screen.findByText("Alertes en cours")).toBeVisible();
    expect(screen.getByText(/82 % de la limite.*Depuis le 02\/01\/2027/)).toBeVisible();
  });

  it("dit ce qui n'a pas pu être mesuré", async () => {
    answer.value = {
      ...FULL,
      alerts: [],
      latest: {
        ...LATEST,
        disk: null,
        cloudinary: { ...LATEST.cloudinary, state: "unavailable", percent: null, basis: null },
      },
    };
    render(<Consumption />);
    expect(await card("Photos (Cloudinary)")).toHaveTextContent("Mesure impossible");
    expect(await card("Disque du serveur")).toHaveTextContent("check.sh");
    expect(screen.queryByText("Alertes en cours")).toBeNull();
  });

  it("dit quand Cloudinary n'est pas configuré", async () => {
    answer.value = {
      ...FULL,
      latest: {
        ...LATEST,
        cloudinary: { ...LATEST.cloudinary, state: "not_configured", percent: null },
      },
    };
    render(<Consumption />);
    expect(await card("Photos (Cloudinary)")).toHaveTextContent("Non configuré");
  });

  it.each([
    ["address", "COGES_PLATFORM_ALERT_EMAIL"],
    ["smtp", "COGES_SMTP_HOST"],
  ])("prévient qu'aucune alerte ne part (%s)", async (missing, setting) => {
    answer.value = { ...FULL, email_missing: missing };
    render(<Consumption />);
    expect(await screen.findByText(/Aucune alerte ne part par e-mail/)).toHaveTextContent(setting);
  });

  it("avant le premier matin, dit quand viendra le relevé", async () => {
    answer.value = { ...FULL, latest: null, months: [], alerts: [] };
    render(<Consumption />);
    expect(await screen.findByText(/Premier relevé demain matin/)).toBeVisible();
  });
});
