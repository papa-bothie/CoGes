import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { PaymentMethodChips } from "./payment-method-chips";
import { METHOD_IMAGES, PaymentMethodIcon, PaymentMethodLabel } from "./payment-method-icon";

describe("Icônes des moyens de paiement (ADR 0145)", () => {
  it("chaque puce garde le nom du moyen pour nom accessible, l'image est décorative", async () => {
    const { container } = render(<PaymentMethodChips value="cash" onChange={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: "Autre moyen" }));
    for (const name of ["Espèces", "Wave", "Orange Money", "Virement", "Carte", "Chèque"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    const images = container.querySelectorAll("img");
    expect(images).toHaveLength(6);
    for (const image of images) {
      expect(image).toHaveAttribute("alt", "");
      expect(image.closest("[aria-hidden]")).not.toBeNull();
    }
  });

  it("les six images du propriétaire, et elles seules", () => {
    expect(Object.values(METHOD_IMAGES).sort()).toEqual([
      "/payment/carte.png",
      "/payment/cheque.png",
      "/payment/especes.png",
      "/payment/orange-money.png",
      "/payment/virement.png",
      "/payment/wave.png",
    ]);
  });

  it("sans fichier : une icône générique (téléphone pour le mobile money)", () => {
    const { container } = render(
      <>
        <PaymentMethodIcon method="mobile_money" />
        <PaymentMethodIcon method="offset" />
        <PaymentMethodIcon method="inconnu" />
      </>,
    );
    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(container.querySelectorAll("[data-fallback='true'] svg")).toHaveLength(3);
  });

  it("en compact, le nom reste lu et montré en infobulle", () => {
    render(<PaymentMethodLabel method="wave" compact />);
    const name = screen.getByText("Wave");
    expect(name).toHaveClass("sr-only");
    expect(name.parentElement).toHaveAttribute("title", "Wave");
  });
});
