import { describe, expect, it } from "vitest";

import { qrDraftOf, qrNumber, qrSettingOf, qrTarget, qrUrl } from "@/lib/receipt-qr";

describe("QR code du ticket (ADR 0151)", () => {
  it("part de « Pas de QR code » avec l'indicatif prérempli", () => {
    expect(qrDraftOf(undefined)).toEqual({ kind: "none", number: "+221 ", url: "", caption: "" });
    expect(
      qrDraftOf({ kind: "whatsapp", number: "221771234567", caption: "Écrivez-nous" }),
    ).toEqual({ kind: "whatsapp", number: "+221771234567", url: "", caption: "Écrivez-nous" });
  });

  it("WhatsApp : le numéro seul, CoGes fabrique le lien", () => {
    expect(qrNumber("+221 77 123 45 67")).toBe("221771234567");
    expect(qrNumber("00221 77 123 45 67")).toBe("221771234567");
    expect(qrNumber("12")).toBeNull();
    expect(qrNumber("77 abc")).toBeNull();
    const check = qrSettingOf({
      kind: "whatsapp",
      number: "+221 77 123 45 67",
      url: "",
      caption: "",
    });
    expect(check.setting).toEqual({ kind: "whatsapp", number: "221771234567" });
    expect(qrTarget(check.setting!)).toBe("https://wa.me/221771234567");
  });

  it("refuse tout lien qui n'est pas https vers un site", () => {
    expect(qrUrl("https://g.page/r/kf/review")).toBe("https://g.page/r/kf/review");
    for (const bad of [
      "http://exemple.sn",
      "javascript:alert(1)",
      "data:text/html,x",
      "https://localhost",
      "https://a b.sn",
      "https://user:pw@exemple.sn",
      `https://exemple.sn/${"a".repeat(290)}`,
      "",
    ]) {
      expect(qrUrl(bad), bad).toBeNull();
    }
    expect(
      qrSettingOf({ kind: "link", number: "", url: "http://x.sn", caption: "" }).error,
    ).toMatch(/https:\/\//);
  });

  it("garde la phrase, bornée à 40 caractères", () => {
    expect(
      qrSettingOf({ kind: "link", number: "", url: "https://exemple.sn", caption: " Merci " })
        .setting,
    ).toEqual({ kind: "link", url: "https://exemple.sn", caption: "Merci" });
    expect(
      qrSettingOf({ kind: "link", number: "", url: "https://exemple.sn", caption: "x".repeat(41) })
        .error,
    ).toMatch(/40 caractères/);
    expect(qrSettingOf({ kind: "none", number: "", url: "http://x", caption: "" }).setting).toEqual(
      { kind: "none" },
    );
  });
});
