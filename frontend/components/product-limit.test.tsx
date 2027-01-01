import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { ProductLimitNotice, ProductUsage, usedPercent } from "./product-limit";

let current: { active_products: number; max_products: number | null };
const GET = vi.fn(async () => current);
vi.mock("@/lib/api/client", () => ({
  api: { GET: () => GET() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => GET.mockClear());

describe("Limite d'articles (prompt 58, ADR 0162)", () => {
  it("arrondit vers le bas : 100 % seulement quand c'est plein", () => {
    expect(usedPercent(499, 500)).toBe(99);
    expect(usedPercent(500, 500)).toBe(100);
    expect(usedPercent(812, 500)).toBe(100);
  });

  it("le compte et sa barre", () => {
    renderWithClient(<ProductUsage active={312} max={500} />);
    expect(screen.getByRole("progressbar", { name: "312 articles sur 500" })).toHaveAttribute(
      "aria-valuenow",
      "62",
    );
    expect(screen.queryByText(/Désactivez-en/)).not.toBeInTheDocument();
  });

  it("sans limite : le nombre seul, sans barre", () => {
    renderWithClient(<ProductUsage active={1} max={null} />);
    expect(screen.getByText("1 article")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("au-dessus de la limite : tout est gardé, et l'écran dit quoi faire", () => {
    renderWithClient(<ProductUsage active={812} max={500} />);
    expect(screen.getByText("812 articles sur 500")).toBeInTheDocument();
    expect(screen.getByText(/Vous gardez tous vos articles/)).toBeInTheDocument();
  });

  it.each([
    [450, /Bientôt la limite de votre offre/],
    [500, /Vous gardez tous vos articles/],
  ])("Stock prévient à %i articles sur 500", async (active, text) => {
    current = { active_products: active, max_products: 500 };
    renderWithClient(<ProductLimitNotice />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Voir l'offre Business" })).toHaveAttribute(
      "href",
      "/settings/subscription",
    );
  });

  it.each([
    [449, 500],
    [9000, null],
  ])("Stock ne dit rien à %i articles (limite %s)", async (active, max) => {
    current = { active_products: active, max_products: max };
    renderWithClient(<ProductLimitNotice />);
    await vi.waitFor(() => expect(GET).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
