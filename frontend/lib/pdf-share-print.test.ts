import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { printPdf } from "@/lib/pdf-share";

const saveBlob = vi.fn();
vi.mock("@/lib/files", () => ({
  saveBlob: (...args: unknown[]) => saveBlob(...args),
  attachmentName: (_: string | null, fallback: string) => fallback,
}));

const pdf = { blob: new Blob(["%PDF-1.7"], { type: "application/pdf" }), filename: "Devis-12.pdf" };

function setPointer(coarse: boolean) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: coarse && query === "(pointer: coarse)",
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
}

function setShare(able: boolean) {
  Object.assign(navigator, {
    share: able ? vi.fn(async () => undefined) : undefined,
    canShare: able ? () => true : undefined,
  });
}

/** Le cadre posé par `printPdf` : on simule son chargement et l'impression du lecteur PDF. */
function loadFrame(print: () => void = vi.fn()) {
  const frame = document.getElementById("coges-print-frame") as HTMLIFrameElement;
  expect(frame).not.toBeNull();
  expect(frame.src).toBe("blob:coges/pdf");
  expect(frame.getAttribute("aria-hidden")).toBe("true");
  vi.spyOn(frame.contentWindow!, "focus").mockImplementation(() => undefined);
  vi.spyOn(frame.contentWindow!, "print").mockImplementation(print);
  frame.dispatchEvent(new Event("load"));
  return frame;
}

beforeEach(() => {
  saveBlob.mockReset();
  URL.createObjectURL = vi.fn(() => "blob:coges/pdf");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => {
  document.getElementById("coges-print-frame")?.remove();
  vi.useRealTimers();
});

describe("imprimer un PDF", () => {
  it("sur ordinateur : le PDF dans un cadre caché, puis la boîte d'impression", async () => {
    setPointer(false);
    setShare(true); // Un ordinateur qui sait partager imprime quand même.
    const print = vi.fn();
    const outcome = printPdf(pdf, { title: "Devis n° 12" });
    const frame = loadFrame(print);
    await expect(outcome).resolves.toBe("printed");
    expect(print).toHaveBeenCalledOnce();
    expect(navigator.share).not.toHaveBeenCalled();
    expect(saveBlob).not.toHaveBeenCalled();
    // Un second appui remplace le cadre et libère l'ancien PDF.
    const again = printPdf(pdf, { title: "Devis n° 12" });
    expect(frame.isConnected).toBe(false);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:coges/pdf");
    loadFrame();
    await again;
  });

  it("sur téléphone : le partage du système", async () => {
    setPointer(true);
    setShare(true);
    await expect(printPdf(pdf, { title: "Bon n° 3" })).resolves.toBe("shared");
    expect(navigator.share).toHaveBeenCalledOnce();
    expect(document.getElementById("coges-print-frame")).toBeNull();
  });

  it("téléphone sans partage de fichier : le cadre d'impression", async () => {
    setPointer(true);
    setShare(false);
    const outcome = printPdf(pdf, { title: "Bon n° 3" });
    loadFrame();
    await expect(outcome).resolves.toBe("printed");
  });

  it("impression refusée par le navigateur : le PDF est téléchargé", async () => {
    setPointer(false);
    const outcome = printPdf(pdf, { title: "Devis n° 12" });
    const frame = loadFrame(() => {
      throw new Error("blocked");
    });
    await expect(outcome).resolves.toBe("downloaded");
    expect(saveBlob).toHaveBeenCalledWith(pdf.blob, "Devis-12.pdf");
    expect(frame.isConnected).toBe(false);
  });

  it("lecteur PDF qui ne se charge jamais : téléchargé après le délai", async () => {
    vi.useFakeTimers();
    setPointer(false);
    const outcome = printPdf(pdf, { title: "Devis n° 12" });
    await vi.advanceTimersByTimeAsync(15_000);
    await expect(outcome).resolves.toBe("downloaded");
    expect(saveBlob).toHaveBeenCalledOnce();
    expect(document.getElementById("coges-print-frame")).toBeNull();
  });
});
