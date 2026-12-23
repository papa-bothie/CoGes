import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";

import { atCap, capText, sellableLeft } from "./product-grid";
import { TicketLine } from "./ticket-line";

function line(overrides: Partial<Schemas["SaleItemRead"]> = {}): Schemas["SaleItemRead"] {
  return {
    id: "item-1",
    product_id: "product-1",
    product_name: "Riz 5 kg",
    sku: "ART-0001",
    price_id: null,
    qty: "2.000",
    unit_price: "2500.00",
    list_price: "2500.00",
    price_changed: false,
    price_reason: null,
    unit_cost: "0.0000",
    cost_unknown: false,
    discount: "0.00",
    tax_rate: "0.0000",
    net_amount: "5000.00",
    tax_amount: "0.00",
    line_total: "5000.00",
    returned_qty: "0.000",
    ...overrides,
  };
}

function setup(item = line(), hint?: string) {
  const onChange = vi.fn();
  const { container } = render(
    <TicketLine
      item={item}
      hint={hint}
      currency="XOF"
      disabled={false}
      onChange={onChange}
      onRemove={vi.fn()}
    />,
  );
  return { onChange, container, user: userEvent.setup() };
}

const usual = (text: string) => text.replace(/[  ]/g, " ");

describe("prix changé sur une ligne (ADR 0107)", () => {
  it("rappelle le prix habituel et envoie le prix tapé avec son motif", async () => {
    const { onChange, user } = setup();
    await user.click(screen.getByRole("button", { name: /changer le prix de riz 5 kg/i }));

    expect(usual(screen.getByText(/prix habituel/i).textContent ?? "")).toContain("2 500");
    const field = screen.getByLabelText("Prix pour cette vente, à l'unité");
    // Un seul champ, au clavier numérique du téléphone : plus de pavé à l'écran.
    expect(field).toHaveAttribute("inputmode", "numeric");
    expect(screen.queryByRole("group", { name: labels.kit.numericPad })).toBeNull();
    await user.clear(field);
    await user.type(field, "2000");
    await user.click(screen.getByRole("button", { name: "Client fidèle" }));
    await user.click(screen.getByRole("button", { name: "Appliquer ce prix" }));

    expect(onChange).toHaveBeenCalledWith({ unit_price: "2000", price_reason: "Client fidèle" });
  });

  it("demande une seconde confirmation pour offrir l'article", async () => {
    const { onChange, user } = setup();
    await user.click(screen.getByRole("button", { name: /changer le prix/i }));
    const field = screen.getByLabelText("Prix pour cette vente, à l'unité");
    await user.clear(field);
    await user.type(field, "0");
    await user.click(screen.getByRole("button", { name: "Appliquer ce prix" }));

    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/offert/);
    await user.click(screen.getByRole("button", { name: "Oui, l'offrir" }));
    expect(onChange).toHaveBeenCalledWith({ unit_price: "0", price_reason: "" });
  });

  it("montre « Prix changé » et revient au prix habituel en un geste", async () => {
    const { onChange, user } = setup(
      line({ unit_price: "2000.00", price_changed: true, price_reason: "Prix négocié" }),
    );
    expect(screen.getByText("Prix changé")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /changer le prix/i }));
    await user.click(screen.getByRole("button", { name: /revenir au prix habituel/i }));
    expect(onChange).toHaveBeenCalledWith({ unit_price: "2500.00" });
  });

  it("n'offre pas de retour au prix habituel quand rien n'a changé", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: /changer le prix/i }));
    expect(screen.queryByRole("button", { name: /revenir au prix habituel/i })).toBeNull();
    expect(screen.queryByText("Prix changé")).toBeNull();
  });

  it("montre un vrai bouton « Changer le prix », trouvable par son nom", () => {
    setup();
    const button = screen.getByRole("button", { name: /^changer le prix de riz 5 kg/i });
    // Le libellé se lit à l'écran, pas seulement au lecteur d'écran.
    expect(button).toHaveTextContent("Changer le prix");
    expect(usual(button.textContent ?? "")).toContain("2 500 F l'unité");
    expect(button.querySelector("svg")).not.toBeNull();
  });

  it("garde le prix habituel barré à côté d'un prix changé", () => {
    setup(line({ unit_price: "2000.00", price_changed: true, price_reason: "Prix négocié" }));
    const struck = screen.getByText((_, element) => element?.tagName === "S");
    expect(usual(struck.textContent ?? "")).toContain("2 500");
    expect(screen.getByText(/prix négocié/i)).toBeInTheDocument();
  });
});

describe("ce qui distingue l'article sur le ticket (ADR 0108)", () => {
  it("montre la description sous le nom, dépliable au toucher", async () => {
    const { user } = setup(line({ product_name: "Huile" }), "5 litres");
    const hint = screen.getByRole("button", { name: /lire toute la description de huile/i });
    expect(hint).toHaveTextContent("5 litres");
    expect(hint).toHaveAttribute("title", "5 litres");
    await user.click(hint);
    expect(hint).toHaveAttribute("aria-expanded", "true");
  });

  it("n'ajoute aucune ligne sans description", () => {
    const { container } = setup();
    expect(container.querySelector('[data-slot="product-hint"]')).toBeNull();
  });
});

describe("plafond du stock (ADR 0109)", () => {
  it("dit ce qui reste vendable, et rien pour un article non suivi", () => {
    expect(sellableLeft({ is_stock_tracked: false }, undefined, true)).toBeNull();
    expect(sellableLeft({ is_stock_tracked: true }, undefined, false)).toBeNull();
    expect(sellableLeft({ is_stock_tracked: true }, undefined, true)).toBe("0");
    expect(atCap("3.000", "3")).toBe(true);
    expect(atCap("3.000", "2")).toBe(false);
    expect(atCap("0", undefined)).toBe(true);
    expect(atCap(null, "50")).toBe(false);
    expect(usual(capText("3.000", "sac"))).toBe("Il n'en reste que 3 sacs.");
    expect(capText("0", "sac")).toBe("Cet article est épuisé : il n'en reste plus.");
  });

  it("désactive + au plafond et le dit sur la ligne", () => {
    render(
      <TicketLine
        item={line({ qty: "3.000" })}
        currency="XOF"
        disabled={false}
        left="3.000"
        unit="sac"
        onChange={vi.fn()}
        onRemove={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Ajouter un Riz 5 kg" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Enlever un Riz 5 kg" })).toBeEnabled();
    expect(usual(screen.getByText(/il n'en reste que/i).textContent ?? "")).toBe(
      "Il n'en reste que 3 sacs.",
    );
  });
});

describe("retirer une ligne d'un geste (prompt 50, bloc P)", () => {
  it("la croix « Retirer Riz 5 kg » retire la ligne entière, même à 5", async () => {
    const onRemove = vi.fn();
    const onChange = vi.fn();
    render(
      <TicketLine
        item={line({ qty: "5.000", line_total: "12500.00" })}
        currency="XOF"
        disabled={false}
        onChange={onChange}
        onRemove={onRemove}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Retirer Riz 5 kg" }));
    expect(onRemove).toHaveBeenCalledTimes(1);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("la croix est inactive pendant l'encaissement", () => {
    render(
      <TicketLine item={line()} currency="XOF" disabled onChange={vi.fn()} onRemove={vi.fn()} />,
    );
    expect(screen.getByRole("button", { name: "Retirer Riz 5 kg" })).toBeDisabled();
  });

  it("la croix n'a pas de texte, mais un nom, une bulle et 48 px", () => {
    setup();
    const button = screen.getByRole("button", { name: "Retirer Riz 5 kg" });
    expect(button.textContent).toBe("");
    expect(button).toHaveAttribute("title", "Retirer Riz 5 kg");
    expect(button.className).toMatch(/min-w-cible/);
  });

  it("le bouton de remise s'appelle « Remise »", () => {
    setup();
    expect(screen.getByRole("button", { name: "Remise" })).toBeInTheDocument();
    expect(screen.queryByText("Faire une remise")).toBeNull();
  });
});
