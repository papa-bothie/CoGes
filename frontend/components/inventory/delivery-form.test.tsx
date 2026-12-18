import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { matchesText } from "@/lib/fold-text";
import { renderWithClient } from "@/test/render";

import { DeliveryForm } from "./delivery-form";

const toasts = vi.hoisted(() =>
  Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    dismiss: vi.fn(),
  }),
);
vi.mock("sonner", () => ({ toast: toasts }));

const permissions = vi.hoisted(() => ({ create: true }));
const depot = vi.hoisted(() => ({ reserve: false }));

vi.mock("@/hooks/use-stock-places", () => ({
  useStockPlaces: () => ({
    store: {
      id: "loc-s",
      name: "Magasin",
      kind: "store",
      is_active: true,
      created_at: "",
      product_count: 0,
    },
    reserve: depot.reserve
      ? {
          id: "loc-r",
          name: "Réserve",
          kind: "reserve",
          is_active: true,
          created_at: "",
          product_count: 0,
        }
      : null,
    hasReserve: depot.reserve,
    canUseReserve: true,
    emptyOnly: false,
    leftInReserve: 0,
    loading: false,
  }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/inventory/receive",
}));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { company: { id: "boutique" }, user: { id: "awa" } } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => permissions.create }));

const SUPPLIERS = Array.from({ length: 12 }, (_, index) => ({
  id: `f${index}`,
  name: index === 11 ? "Société Générale" : `Grossiste ${index}`,
}));

const RICE = {
  product_id: "riz",
  sku: "ART-0001",
  barcode: "4006381333931",
  name: "Riz 25 kg",
  unit: "sac",
  category_id: null,
  category_name: null,
  is_stock_tracked: true,
  qty_on_hand: "5.000",
  avg_cost: "100.0000",
  last_purchase_cost: "100.0000",
  unit_price: "15500.00",
};

vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string, init?: { params?: { path?: { code?: string } } }) => {
      if (path === "/api/v1/inventory/products/by-barcode/{code}") {
        const code = init?.params?.path?.code;
        if (code === "4006381333931") return RICE;
        throw new ApiError(404, "product_not_found", "Aucun article ne porte ce code.", {
          code,
          deleted_product: code === "5901234123457",
        });
      }
      if (path === "/api/v1/suppliers") {
        const query = (init?.params as { query?: { search?: string } } | undefined)?.query;
        const items = SUPPLIERS.filter(
          (item) => !query?.search || matchesText(item.name, query.search),
        );
        return { items, page: 1, page_size: 100, total: items.length };
      }
      return { items: [], page: 1, page_size: 100, total: 0 };
    }),
    POST: vi.fn(),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const DRAFT_KEY = "coges:draft:v1:boutique:awa:delivery";

/** La douchette tape le code dans la recherche, puis Entrée : la caméra ne s'ouvre pas. */
async function scanWithGun(code: string) {
  const field = screen.getByRole("searchbox", { name: "Chercher un autre article" });
  await userEvent.type(field, `${code}{Enter}`);
}

beforeEach(() => {
  permissions.create = true;
  depot.reserve = false;
  window.localStorage.clear();
  vi.mocked(api.GET).mockClear();
});

afterEach(() => window.localStorage.clear());

describe("Recevoir une livraison : scan", { timeout: 20_000 }, () => {
  it("ajoute la ligne au premier scan, puis une pièce de plus au second", async () => {
    renderWithClient(<DeliveryForm />);
    await scanWithGun("4006 3813 33931");

    const qty = await screen.findByLabelText("Quantité : Riz 25 kg");
    expect(qty).toHaveValue("1");
    expect(qty).toHaveFocus();
    expect(screen.getByLabelText("Prix d'achat (facultatif) : Riz 25 kg")).toHaveValue("100");
    expect(api.GET).toHaveBeenCalledWith("/api/v1/inventory/products/by-barcode/{code}", {
      params: { path: { code: "4006381333931" } },
    });

    await scanWithGun("4006381333931");
    await waitFor(() => expect(screen.getByLabelText("Quantité : Riz 25 kg")).toHaveValue("2"));
    expect(screen.getAllByLabelText("Quantité : Riz 25 kg")).toHaveLength(1);
    expect(screen.getByText(/était déjà sur la livraison/)).toBeInTheDocument();
  });

  it("retire une ligne, puis « Annuler » la remet avec sa quantité (ADR 0150)", async () => {
    renderWithClient(<DeliveryForm />);
    await scanWithGun("4006381333931");
    const qty = await screen.findByLabelText("Quantité : Riz 25 kg");
    await userEvent.clear(qty);
    await userEvent.type(qty, "7");
    await userEvent.click(screen.getByRole("button", { name: "Retirer Riz 25 kg" }));
    expect(screen.queryByLabelText("Quantité : Riz 25 kg")).toBeNull();
    const [message, options] = toasts.mock.calls.at(-1)!;
    expect(message).toBe("Article retiré");
    act(() => options.action.onClick());
    expect(await screen.findByLabelText("Quantité : Riz 25 kg")).toHaveValue("7");
  });

  it("plus de 10 fournisseurs : chercher puis Entrée choisit la puce (ADR 0150)", async () => {
    renderWithClient(<DeliveryForm />);
    const field = await screen.findByRole("combobox", { name: "Chercher un fournisseur" });
    await userEvent.type(field, "societe");
    await waitFor(() =>
      expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
        "Société Générale",
      ]),
    );
    await userEvent.keyboard("{Enter}");
    const group = screen.getByRole("group", { name: "Qui livre ?" });
    await waitFor(() =>
      expect(within(group).getByRole("button", { name: "Société Générale" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("dit l'effet exact avant la validation, et garde les lignes dans le brouillon", async () => {
    renderWithClient(<DeliveryForm />);
    await scanWithGun("4006381333931");
    const qty = await screen.findByLabelText("Quantité : Riz 25 kg");
    await userEvent.clear(qty);
    await userEvent.type(qty, "20");

    const effects = screen.getByRole("list", { name: "Après la livraison" });
    expect(effects).toHaveTextContent("Riz 25 kg : 5 → 25");
    expect(screen.getByText(/le prix moyen se recalcule/)).toBeInTheDocument();

    await waitFor(() => {
      const stored = JSON.parse(window.localStorage.getItem(DRAFT_KEY) ?? "{}");
      expect(stored.fields?.lines).toEqual([{ productId: "riz", qty: "20", cost: "100" }]);
    });
  });

  it("un code inconnu propose de créer l'article, avec le code", async () => {
    renderWithClient(<DeliveryForm />);
    await scanWithGun("3017620422003");
    expect(await screen.findByText("Cet article n'existe pas encore. Le créer ?")).toBeVisible();
    expect(screen.getByText("Code-barres : 3017620422003")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Créer l'article" }));
    expect(await screen.findByRole("dialog", { name: "Nouvel article" })).toBeVisible();
    expect(screen.getByLabelText("Quantité reçue")).toHaveValue("1");
  });

  it("sans le droit de créer, renvoie au gérant et montre le code", async () => {
    permissions.create = false;
    renderWithClient(<DeliveryForm />);
    await scanWithGun("3017620422003");
    expect(
      await screen.findByText("Cet article n'existe pas. Demandez au gérant de le créer."),
    ).toBeVisible();
    expect(screen.getByText("Code-barres : 3017620422003")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Créer l'article" })).not.toBeInTheDocument();
  });

  it("un article supprimé est dit tel, sans proposer de le recréer", async () => {
    renderWithClient(<DeliveryForm />);
    await scanWithGun("5901234123457");
    expect(await screen.findByText(/était celui d'un article supprimé/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Créer l'article" })).not.toBeInTheDocument();
  });
});

describe("Recevoir une livraison : où la ranger (prompt 49, F2)", { timeout: 20_000 }, () => {
  it("sans réserve, la question ne paraît pas", async () => {
    renderWithClient(<DeliveryForm />);
    await screen.findByText("Qui livre ?");
    expect(screen.queryByText("Où rangez-vous cette livraison ?")).toBeNull();
  });

  it("« Recevoir au dépôt » depuis la page Dépôt : « Au dépôt » déjà choisi (point 7.3)", async () => {
    depot.reserve = true;
    window.localStorage.setItem("coges:delivery-place", "store");
    renderWithClient(<DeliveryForm place="reserve" />);
    const group = await screen.findByRole("group", { name: "Où rangez-vous cette livraison ?" });
    expect(within(group).getByRole("button", { name: "Au dépôt" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("avec une réserve, propose le dernier lieu choisi, et se change", async () => {
    depot.reserve = true;
    window.localStorage.setItem("coges:delivery-place", "reserve");
    renderWithClient(<DeliveryForm />);
    const group = await screen.findByRole("group", { name: "Où rangez-vous cette livraison ?" });
    const reserve = within(group).getByRole("button", { name: "Au dépôt" });
    expect(reserve).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(within(group).getByRole("button", { name: "En boutique" }));
    expect(within(group).getByRole("button", { name: "En boutique" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("« Ajouter du stock » depuis « Nouvel article » : quantité et lieu déjà saisis (ADR 0149)", async () => {
    depot.reserve = true;
    window.localStorage.setItem("coges:delivery-place", "store");
    const original = vi.mocked(api.GET).getMockImplementation()!;
    vi.mocked(api.GET).mockImplementation((async (path: string, init?: unknown) => {
      const query = (init as { params?: { query?: { product_id?: string[] } } } | undefined)?.params
        ?.query;
      if (path === "/api/v1/inventory/stock" && query?.product_id?.[0] === "riz") {
        return { items: [RICE], page: 1, page_size: 1, total: 1 };
      }
      return (original as unknown as (p: string, i?: unknown) => Promise<unknown>)(path, init);
    }) as typeof original);
    try {
      renderWithClient(<DeliveryForm productId="riz" qty="12" place="reserve" />);
      expect(await screen.findByLabelText("Quantité : Riz 25 kg")).toHaveValue("12");
      const group = screen.getByRole("group", { name: "Où rangez-vous cette livraison ?" });
      expect(within(group).getByRole("button", { name: "Au dépôt" })).toHaveAttribute(
        "aria-pressed",
        "true",
      );
    } finally {
      vi.mocked(api.GET).mockImplementation(original);
    }
  });

  it("une quantité illisible dans l'adresse laisse la ligne vide", async () => {
    const original = vi.mocked(api.GET).getMockImplementation()!;
    vi.mocked(api.GET).mockImplementation((async (path: string, init?: unknown) => {
      const query = (init as { params?: { query?: { product_id?: string[] } } } | undefined)?.params
        ?.query;
      if (path === "/api/v1/inventory/stock" && query?.product_id?.[0] === "riz") {
        return { items: [RICE], page: 1, page_size: 1, total: 1 };
      }
      return (original as unknown as (p: string, i?: unknown) => Promise<unknown>)(path, init);
    }) as typeof original);
    try {
      renderWithClient(<DeliveryForm productId="riz" qty="-3" />);
      expect(await screen.findByLabelText("Quantité : Riz 25 kg")).toHaveValue("");
    } finally {
      vi.mocked(api.GET).mockImplementation(original);
    }
  });

  it("les deux lieux ont leur icône et leur couleur (vert, ambre), pas l'orange du Stock", async () => {
    depot.reserve = true;
    window.localStorage.setItem("coges:delivery-place", "reserve");
    renderWithClient(<DeliveryForm />);
    const group = await screen.findByRole("group", { name: "Où rangez-vous cette livraison ?" });
    const shop = within(group).getByRole("button", { name: "En boutique" });
    const depotChip = within(group).getByRole("button", { name: "Au dépôt" });
    expect(depotChip).toHaveAttribute("data-place", "reserve");
    expect(depotChip.className).toContain("bg-depot-teinte");
    expect(depotChip.querySelector("svg")).not.toBeNull();
    await userEvent.click(shop);
    expect(shop).toHaveAttribute("data-place", "store");
    expect(shop.className).toContain("bg-ventes-teinte");
    expect(shop.className).not.toMatch(/bg-stock/);
    expect(shop.querySelector("svg")).not.toBeNull();
  });
});
