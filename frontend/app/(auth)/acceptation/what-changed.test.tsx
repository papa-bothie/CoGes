import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { WhatChanged } from "./what-changed";

const me = vi.hoisted(() => ({ data: undefined as unknown }));
vi.mock("@/hooks/use-me", () => ({ useMe: () => me }));

const SENTENCE =
  "Nos conditions sont à jour : nouvelles offres Pro et Business, nombre d'articles par offre, paiement pour 1 mois, 6 mois ou 1 an, et liste des prestataires complétée.";

function user(must: boolean, version: string | null) {
  me.data = { user: { must_accept_legal: must, legal_accepted_version: version } };
}

describe("ce qui change (ADR 0153)", () => {
  beforeEach(() => {
    me.data = undefined;
  });

  it("dit en une phrase ce qui change à qui avait accepté l'ancienne version", () => {
    user(true, "2026-12-01");
    render(<WhatChanged />);
    expect(screen.getByText(SENTENCE)).toBeInTheDocument();
  });

  it("ne dit rien à la première acceptation, ni tant que l'identité n'est pas lue", () => {
    const { container, rerender } = render(<WhatChanged />);
    expect(container).toBeEmptyDOMElement();
    user(true, null);
    rerender(<WhatChanged />);
    expect(container).toBeEmptyDOMElement();
  });
});
