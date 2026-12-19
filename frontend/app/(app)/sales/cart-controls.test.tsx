import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CartClearButton, WithVatToggle } from "./cart-controls";

/** Retouches de la caisse du 19 décembre 2026 (ADR 0150). */
describe("corbeille « Vider le panier »", () => {
  it("n'affiche que l'icône, garde son nom, sa bulle et 48 px", async () => {
    const onClear = vi.fn();
    render(<CartClearButton onClear={onClear} disabled={false} />);
    const button = screen.getByRole("button", { name: "Vider le panier" });
    expect(button.textContent).toBe("");
    expect(button).toHaveAttribute("title", "Vider le panier");
    expect(button.className).toMatch(/min-h-cible/);
    expect(button.className).toMatch(/min-w-cible/);
    await userEvent.click(button);
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("est inactive pendant l'encaissement", () => {
    render(<CartClearButton onClear={vi.fn()} disabled />);
    expect(screen.getByRole("button", { name: "Vider le panier" })).toBeDisabled();
  });
});

describe("case « Avec TVA »", () => {
  it("dit seulement « Avec TVA », sans explication", () => {
    const { container } = render(
      <WithVatToggle checked={false} onCheckedChange={vi.fn()} />,
    );
    expect(screen.getByRole("switch", { name: "Avec TVA" })).toBeInTheDocument();
    expect(container.textContent).toBe("Avec TVA");
  });

  it("envoie le nouveau choix", async () => {
    const onCheckedChange = vi.fn();
    render(<WithVatToggle checked={false} onCheckedChange={onCheckedChange} />);
    await userEvent.click(screen.getByRole("switch", { name: "Avec TVA" }));
    expect(onCheckedChange).toHaveBeenCalledWith(true);
  });
});
