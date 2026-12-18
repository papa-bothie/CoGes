import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CartBar } from "./cart-bar";

/** Barre du panier sur téléphone (prompt 50, bloc P, ADR 0150). */
let report: ((entries: { isIntersecting: boolean }[]) => void) | null = null;

beforeEach(() => {
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        report = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  report = null;
});

function setup(count: number) {
  const cart = createRef<HTMLElement>();
  const utils = render(
    <>
      <aside ref={cart} tabIndex={-1} aria-label="Reçu" />
      <CartBar count={count} total="12 500 F" cart={cart} />
    </>,
  );
  return { cart, ...utils };
}

describe("Barre du panier", () => {
  it("absente sans article", () => {
    setup(0);
    expect(screen.queryByRole("region", { name: "Panier" })).toBeNull();
  });

  it("« 3 articles · 12 500 F · Voir le panier », dans une région sans annonce", () => {
    setup(3);
    const region = screen.getByRole("region", { name: "Panier" });
    expect(region).toHaveTextContent("3 articles · 12 500 F");
    expect(region).toHaveTextContent("Voir le panier");
    expect(region).not.toHaveAttribute("aria-live");
    expect(region.className).toContain("md:hidden");
    expect(region.className).toContain("safe-area-inset-bottom");
  });

  it("un article au singulier", () => {
    setup(1);
    expect(screen.getByRole("region", { name: "Panier" })).toHaveTextContent("1 article ·");
  });

  it("un toucher mène au panier", async () => {
    const { cart } = setup(2);
    const scroll = vi.fn();
    cart.current!.scrollIntoView = scroll;
    await userEvent.click(screen.getByRole("button", { name: /Voir le panier/ }));
    expect(scroll).toHaveBeenCalled();
    expect(cart.current).toHaveFocus();
  });

  it("disparaît quand le panier est à l'écran : rien de caché", () => {
    setup(2);
    act(() => report?.([{ isIntersecting: true }]));
    expect(screen.queryByRole("region", { name: "Panier" })).toBeNull();
    act(() => report?.([{ isIntersecting: false }]));
    expect(screen.getByRole("region", { name: "Panier" })).toBeInTheDocument();
  });
});
