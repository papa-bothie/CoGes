import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { ShopView } from "./shop-view";

const t = labels.settingsScreens.shop;
const q = t.qr;
let settings: Record<string, unknown> = {};
let manager = true;
const patch = vi.fn(async () => ({}));
const previews: unknown[] = [];

vi.mock("@/hooks/use-permission", () => ({ usePermission: () => manager }));
vi.mock("@/lib/api/client", () => ({
  api: {
    PATCH: (...args: unknown[]) => patch(...(args as [])),
    GET: vi.fn(async (path: string, init?: { params?: { query?: unknown } }) => {
      if (path.endsWith("/receipt-qr/preview")) {
        previews.push(init?.params?.query);
        return {
          data: new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }),
          response: { ok: true, status: 200 },
        };
      }
      return {
        id: "c1",
        name: "Boutique",
        slug: "boutique",
        currency: "XOF",
        timezone: "Africa/Dakar",
        settings,
        address: "Rue 10",
        phone: null,
        wave_number: null,
        ninea: null,
        rc: null,
        receipt_footer: null,
        email: null,
        created_at: "2026-11-04T09:00:00Z",
        updated_at: "2026-11-04T09:00:00Z",
        logo_updated_at: null,
      };
    }),
  },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  settings = {};
  manager = true;
  patch.mockClear();
  previews.length = 0;
});

function sent(): Record<string, unknown> {
  const call = patch.mock.calls.at(-1) as unknown as [
    string,
    { body: { settings: Record<string, unknown> } },
  ];
  return call[1].body.settings;
}

describe("QR code sur le ticket (ADR 0151)", () => {
  it("part de « Pas de QR code » et l'envoie tel quel", async () => {
    renderWithClient(<ShopView />);
    const none = await screen.findByRole("button", { name: q.kinds.none });
    expect(none).toHaveAttribute("aria-pressed", "true");
    for (const kind of ["whatsapp", "google_review", "link"] as const) {
      expect(screen.getByRole("button", { name: q.kinds[kind] })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: t.save }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(sent().receipt_qr).toEqual({ kind: "none" });
  });

  it("WhatsApp : +221 prérempli, numéro seul envoyé, aperçu demandé", async () => {
    renderWithClient(<ShopView />);
    fireEvent.click(await screen.findByRole("button", { name: q.kinds.whatsapp }));
    const number = screen.getByLabelText(q.number);
    expect(number).toHaveValue("+221 ");
    fireEvent.change(number, { target: { value: "+221 77 123 45 67" } });
    fireEvent.change(screen.getByLabelText(q.caption), {
      target: { value: "Écrivez-nous" },
    });
    expect(await screen.findByText(q.leadsTo("https://wa.me/221771234567"))).toBeInTheDocument();
    expect(
      await screen.findByRole("img", { name: q.previewAlt("https://wa.me/221771234567") }),
    ).toBeInTheDocument();
    expect(previews.at(-1)).toEqual({ kind: "whatsapp", number: "221771234567" });
    fireEvent.click(screen.getByRole("button", { name: t.save }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(sent().receipt_qr).toEqual({
      kind: "whatsapp",
      number: "221771234567",
      caption: "Écrivez-nous",
    });
  });

  it("refuse un lien qui n'est pas https, sans rien envoyer", async () => {
    renderWithClient(<ShopView />);
    fireEvent.click(await screen.findByRole("button", { name: q.kinds.link }));
    fireEvent.change(screen.getByLabelText(q.url), { target: { value: "http://exemple.sn" } });
    fireEvent.click(screen.getByRole("button", { name: t.save }));
    expect(await screen.findByText(/Collez un lien qui commence par https/)).toBeInTheDocument();
    expect(screen.getByLabelText(q.url)).toHaveAttribute("aria-invalid", "true");
    expect(patch).not.toHaveBeenCalled();
    expect(previews).toEqual([]);
  });

  it("relit le réglage enregistré et garde les autres réglages", async () => {
    settings = {
      receipt_format: "a4",
      receipt_qr: { kind: "google_review", url: "https://g.page/r/kf/review", caption: "Merci" },
    };
    renderWithClient(<ShopView />);
    expect(await screen.findByRole("button", { name: q.kinds.google_review })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByLabelText(q.url)).toHaveValue("https://g.page/r/kf/review");
    expect(screen.getByLabelText(q.caption)).toHaveValue("Merci");
    fireEvent.click(screen.getByRole("button", { name: t.save }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(sent().receipt_format).toBe("a4");
    expect(sent().receipt_qr).toEqual({
      kind: "google_review",
      url: "https://g.page/r/kf/review",
      caption: "Merci",
    });
  });

  it("sans le droit, les choix sont désactivés et aucun aperçu n'est demandé", async () => {
    manager = false;
    settings = { receipt_qr: { kind: "link", url: "https://exemple.sn" } };
    renderWithClient(<ShopView />);
    expect(await screen.findByRole("button", { name: q.kinds.none })).toBeDisabled();
    expect(previews).toEqual([]);
  });
});
