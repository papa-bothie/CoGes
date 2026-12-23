import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { renderWithClient } from "@/test/render";

import { marginLine, NewProductForm } from "./new-product-form";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
const me = vi.hoisted(() => ({ features: [] as string[] }));
vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({ data: { plan: { features: me.features } } }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({ usePermission: () => true }));
const CATEGORIES = {
  items: [
    { id: "cereales", name: "Céréales", parent_id: null },
    { id: "huiles", name: "Huiles", parent_id: null },
  ],
  page: 1,
  page_size: 100,
  total: 2,
};
const STORE = { id: "boutique", kind: "store", name: "Magasin", is_active: true, product_count: 3 };
const DEPOT = { id: "depot", kind: "reserve", name: "Réserve", is_active: true, product_count: 2 };
const world = vi.hoisted(() => ({
  locations: [] as unknown[],
  lookalikes: [] as unknown[],
}));
vi.mock("@/lib/api/client", () => ({
  api: {
    GET: vi.fn(async (path: string) => {
      if (path === "/api/v1/inventory/locations") {
        return { items: world.locations, page: 1, page_size: 100, total: world.locations.length };
      }
      if (path === "/api/v1/inventory/products/lookalikes") return { items: world.lookalikes };
      return CATEGORIES;
    }),
    POST: vi.fn(async () => ({ product: { id: "riz" }, opening_movement: null })),
    PATCH: vi.fn(),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  vi.mocked(api.POST).mockClear();
  world.locations = [];
  world.lookalikes = [];
  me.features = [];
});

describe("marge en direct", () => {
  it("dit ce qu'on gagne, ou ce qu'on perd", () => {
    expect(marginLine("15500", "14000", "sac", "XOF")).toEqual({
      text: "Vous gagnez 1 500 F sur chaque sac",
      tone: "gain",
    });
    expect(marginLine("900", "1000", "paquet", "XOF").text).toBe(
      "Attention : vous perdez 100 F à chaque vente",
    );
    expect(marginLine("900", "900", "piece", "XOF").text).toBe(
      "Vous ne gagnez rien sur cet article",
    );
    expect(marginLine("900", "", "piece", "XOF").text).toBe(
      "Indiquez les deux prix pour voir ce que vous gagnez",
    );
  });
});

describe("Nouvel article", { timeout: 15_000 }, () => {
  it("ne demande ni référence, ni TVA, ni suivi du stock", async () => {
    renderWithClient(<NewProductForm />);
    expect(screen.queryByText(/SKU|Référence|TVA|Suivi/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scanner le code-barres" })).toBeInTheDocument();
  });

  it("crée l'article et son stock d'ouverture en un envoi", async () => {
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Riz brisé 25 kg");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "15500");
    await userEvent.type(screen.getByLabelText("Prix d'achat (facultatif)"), "14000");
    await userEvent.click(screen.getByRole("button", { name: "Vendu par : Pièce" }));
    await userEvent.click(screen.getByRole("option", { name: "Sac" }));
    await userEvent.click(screen.getByRole("button", { name: "Catégorie : Sans catégorie" }));
    await userEvent.click(await screen.findByRole("option", { name: "Céréales" }));
    const stock = screen.getByLabelText("Quantité en stock");
    const warn = screen.getByLabelText("Seuil d’alerte");
    await userEvent.clear(stock);
    await userEvent.type(stock, "12");
    await userEvent.type(warn, "3");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));

    expect(api.POST).toHaveBeenCalledWith("/api/v1/inventory/products", {
      body: {
        name: "Riz brisé 25 kg",
        description: null,
        unit: "sac",
        unit_price: "15500",
        cost_price: "14000",
        category_id: "cereales",
        barcode: null,
        is_stock_tracked: true,
        default_tax_rate: null,
        opening_qty: "12",
        reorder_point: "3",
        location_id: null,
        tax_exempt: false,
      },
    });
  });

  it("enregistre un stock sans prix d'achat, à coût inconnu (ADR 0138)", async () => {
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Savon");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "300");
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "10");
    expect(
      screen.getByText(
        "Laissez vide si vous ne le connaissez pas : le bénéfice sera calculé quand le gérant l'aura renseigné.",
      ),
    ).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Enregistrer l'article" });
    expect(save).toBeEnabled();
    await userEvent.click(save);
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/products",
      expect.objectContaining({
        body: expect.objectContaining({ cost_price: null, opening_qty: "10" }),
      }),
    );
  });

  it("envoie un prix d'achat de 0 tel quel : gratuit n'est pas inconnu", async () => {
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Échantillon");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "300");
    await userEvent.type(screen.getByLabelText("Prix d'achat (facultatif)"), "0");
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "2");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/products",
      expect.objectContaining({ body: expect.objectContaining({ cost_price: "0" }) }),
    );
  });

  it("envoie la description sans les espaces de bord et compte les caractères", async () => {
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Huile 1 L");
    const description = screen.getByLabelText("Description (facultatif)");
    await userEvent.type(description, "  Bouteille{enter}consignée  ");
    expect(screen.getByText("23 / 500 caractères")).toBeInTheDocument();
    expect(description).toHaveAttribute("maxlength", "500");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "1200");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));

    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/products",
      expect.objectContaining({
        body: expect.objectContaining({ description: "Bouteille\nconsignée" }),
      }),
    );
  });

  it("avec un dépôt qui reçoit, demande où ranger le stock de départ", async () => {
    world.locations = [STORE, DEPOT];
    me.features = ["stock_locations"];
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Sucre 1 kg");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "800");
    expect(screen.queryByText("Où ranger ce stock ?")).not.toBeInTheDocument();
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "20");
    const depot = await screen.findByRole("button", { name: "Au dépôt" });
    expect(screen.getByRole("button", { name: "En boutique" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await userEvent.click(depot);
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/products",
      expect.objectContaining({ body: expect.objectContaining({ location_id: "depot" }) }),
    );
  });

  it("« Vendu par » est une liste des 11 unités, en mots", async () => {
    renderWithClient(<NewProductForm />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par : Pièce" }));
    const units = screen.getAllByRole("option").map((option) => option.textContent);
    expect(units).toHaveLength(11);
    expect(units).toContain("Mètre carré (m²)");
    expect(units).toContain("Seau");
    await userEvent.click(screen.getByRole("option", { name: "Mètre cube (m³)" }));
    expect(screen.getByRole("button", { name: "Vendu par : Mètre cube (m³)" })).toBeInTheDocument();
  });

  it("« + Nouvelle catégorie » la crée sans quitter le formulaire et la choisit", async () => {
    vi.mocked(api.POST).mockResolvedValueOnce({
      id: "epices",
      name: "Épices",
      parent_id: null,
    } as never);
    renderWithClient(<NewProductForm />);
    await userEvent.click(screen.getByRole("button", { name: "Catégorie : Sans catégorie" }));
    await screen.findByRole("option", { name: "Céréales" });
    await userEvent.click(screen.getByRole("button", { name: "+ Nouvelle catégorie" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Nom de la catégorie"), "Épices{Enter}");
    expect(api.POST).toHaveBeenCalledWith("/api/v1/categories", { body: { name: "Épices" } });
    expect(await screen.findByRole("button", { name: "Catégorie : Épices" })).toBeInTheDocument();
  });

  it("sans dépôt, ou repassée sur Pro, ne pose pas la question", async () => {
    world.locations = [STORE, DEPOT];
    me.features = [];
    renderWithClient(<NewProductForm />);
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "20");
    await userEvent.click(screen.getByRole("button", { name: "Catégorie : Sans catégorie" }));
    await screen.findByRole("option", { name: "Céréales" });
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByText("Où ranger ce stock ?")).not.toBeInTheDocument();
  });

  it("un article pareil existe : prévient avant d'enregistrer, puis « Créer quand même »", async () => {
    world.locations = [STORE, DEPOT];
    me.features = ["stock_locations"];
    world.lookalikes = [
      {
        product_id: "riz-existant",
        name: "Riz brisé 25 kg",
        description: null,
        unit: "sac",
        is_stock_tracked: true,
        same_barcode: false,
        qty_on_hand: "38.000",
        locations: [
          { location_id: "boutique", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
          { location_id: "depot", kind: "reserve", name: "Réserve", qty_on_hand: "30.000" },
        ],
      },
    ];
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "riz brise 25kg");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "15500");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Cet article existe déjà");
    expect(alert).toHaveTextContent("Riz brisé 25 kg");
    expect(alert).toHaveTextContent("En boutique 8 sacs · Au dépôt 30 sacs");
    expect(api.GET).toHaveBeenCalledWith("/api/v1/inventory/products/lookalikes", {
      params: { query: { name: "riz brise 25kg", barcode: undefined } },
    });
    expect(api.POST).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Ajouter du stock à cet article" })).toHaveAttribute(
      "href",
      "/inventory/receive?product=riz-existant",
    );
    await userEvent.click(screen.getByRole("button", { name: "Créer quand même" }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/inventory/products",
      expect.objectContaining({ body: expect.objectContaining({ name: "riz brise 25kg" }) }),
    );
  });

  it("même code-barres : pas de « Créer quand même », le serveur le refuserait", async () => {
    world.lookalikes = [
      {
        product_id: "huile",
        name: "Huile 1 L",
        description: "Bouteille",
        unit: "bouteille",
        is_stock_tracked: true,
        same_barcode: true,
        qty_on_hand: "5.000",
        locations: [],
      },
    ];
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Huile");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "1200");
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Même code-barres");
    expect(alert).toHaveTextContent("En stock : 5 bouteilles");
    expect(screen.queryByRole("button", { name: "Créer quand même" })).not.toBeInTheDocument();
  });

  it("« Ajouter du stock » reprend la quantité saisie et le lieu choisi", async () => {
    world.locations = [STORE, DEPOT];
    me.features = ["stock_locations"];
    world.lookalikes = [
      {
        product_id: "riz-existant",
        name: "Riz brisé 25 kg",
        description: null,
        unit: "sac",
        is_stock_tracked: true,
        same_barcode: false,
        qty_on_hand: "8.000",
        locations: [
          { location_id: "boutique", kind: "store", name: "Magasin", qty_on_hand: "8.000" },
          { location_id: "depot", kind: "reserve", name: "Réserve", qty_on_hand: "0.000" },
        ],
      },
    ];
    renderWithClient(<NewProductForm />);
    await userEvent.type(screen.getByLabelText("Nom de l'article"), "Riz brisé 25 kg");
    await userEvent.type(screen.getByLabelText("Prix de vente (F)"), "15500");
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "12");
    await userEvent.click(await screen.findByRole("button", { name: "Au dépôt" }));
    await userEvent.click(screen.getByRole("button", { name: "Enregistrer l'article" }));

    const alert = await screen.findByRole("alert");
    // Rien au dépôt : pas de « Au dépôt 0 ».
    expect(alert).toHaveTextContent("En boutique 8 sacs");
    expect(alert).not.toHaveTextContent("Au dépôt");
    expect(screen.getByRole("link", { name: "Ajouter du stock à cet article" })).toHaveAttribute(
      "href",
      "/inventory/receive?product=riz-existant&qty=12&place=reserve",
    );
  });

  it("« Où ranger ce stock ? » : l'icône et la couleur de chaque lieu, pas l'orange", async () => {
    world.locations = [STORE, DEPOT];
    me.features = ["stock_locations"];
    renderWithClient(<NewProductForm />);
    const stock = screen.getByLabelText("Quantité en stock");
    await userEvent.clear(stock);
    await userEvent.type(stock, "20");
    const depot = await screen.findByRole("button", { name: "Au dépôt" });
    const shop = screen.getByRole("button", { name: "En boutique" });
    expect(shop).toHaveAttribute("data-place", "store");
    expect(shop.querySelector("svg")).not.toBeNull();
    expect(shop.className).toContain("bg-ventes-teinte");
    expect(shop.className).not.toMatch(/bg-stock/);
    await userEvent.click(depot);
    expect(depot.className).toContain("bg-depot-teinte");
    expect(depot.className).toContain("border-depot");
    expect(depot.className).not.toMatch(/bg-stock/);
    expect(depot.querySelector("svg")).not.toBeNull();
  });
});
