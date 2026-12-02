import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { nextStatuses } from "./[id]/quote-detail-view";
import { cleanNumber, linesPayload } from "./quote-editor";
import { QUOTE_FILTERS, QuotesListView } from "./quotes-list-view";

let features: string[] = [];
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/sales/quotes",
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { plan: { features }, permissions: ["quotes:read", "sales:read"] } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: () => true,
  Can: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(async () => ({ items: [], page: 1, page_size: 100, total: 0 })) },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

describe("saisie d'un devis", () => {
  it("lit les nombres à la française, jamais en float", () => {
    expect(cleanNumber("1 500")).toBe("1500");
    expect(cleanNumber("2,5")).toBe("2.5");
    expect(cleanNumber("-3")).toBe("");
    expect(cleanNumber("abc")).toBe("");
  });

  it("un prix vide laisse le serveur prendre celui du catalogue", () => {
    const [line] = linesPayload([
      { key: "a", productId: "p1", name: "Riz", qty: "3", price: "", discount: "" },
    ]);
    expect(line).toEqual({ product_id: "p1", qty: "3", unit_price: null, discount: "0" });
  });
});

describe("statuts proposés", () => {
  it("suivent les règles du serveur", () => {
    expect(nextStatuses("draft")).toEqual(["accepted", "refused"]);
    expect(nextStatuses("sent")).toEqual(["negotiating", "accepted", "refused"]);
    expect(nextStatuses("converted")).toEqual([]);
    expect(nextStatuses("expired")).toEqual([]);
    expect(nextStatuses("refused")).toEqual([]);
  });

  it("les puces couvrent chaque statut une seule fois", () => {
    const covered = Object.values(QUOTE_FILTERS).flat();
    expect(new Set(covered).size).toBe(covered.length);
    expect(new Set(covered)).toEqual(
      new Set(["draft", "sent", "negotiating", "accepted", "converted", "refused", "expired"]),
    );
  });
});

describe("liste des devis", () => {
  it("sur Pro : la carte Business, jamais un 403 brut", () => {
    features = ["sales"];
    renderWithClient(<QuotesListView />);
    expect(screen.getByTestId("locked-feature")).toBeInTheDocument();
    expect(screen.getByText(labels.quotes.locked.title)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: labels.quotes.newQuote })).toBeNull();
  });

  it("sur Business : la liste et « Nouveau devis »", async () => {
    features = ["sales", "quotes"];
    renderWithClient(<QuotesListView />);
    expect(screen.queryByTestId("locked-feature")).toBeNull();
    expect(await screen.findByText(labels.quotes.empty)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: labels.quotes.newQuote })).toHaveAttribute(
      "href",
      "/sales/quotes/new",
    );
    expect(screen.getByRole("link", { name: /Devis/, current: "page" })).toBeInTheDocument();
  });
});
