import { describe, expect, it } from "vitest";

import { describeProblem, formatBytes, formatMeter, jobLabel } from "./system";

describe("motifs de panne en mots", () => {
  it.each([
    ["heartbeat_missing:worker", "Battement absent : Worker (tâches)"],
    ["beat_tick_missing", "Le planificateur ne fait plus tourner de tâche"],
    ["outbox_dead_lettered:1", "1 événement au rebut, à rejouer à la main"],
    ["outbox_dead_lettered:3", "3 événements au rebut, à rejouer à la main"],
    ["audit_partition_missing:2027-03", "Partition du journal d'audit manquante : 03/2027"],
    [
      "audit_default_not_empty",
      "Le journal d'audit s'écrit dans la partition par défaut : lignes à déplacer",
    ],
    ["job_failed:reconcile.rebuild_stock_all", "Dernière exécution en échec : Recalcul du stock"],
    [
      "job_companies_failed:ml_infer.infer_all",
      "En échec pour au moins une entreprise : Intelligence : prévisions",
    ],
  ])("%s", (code, text) => {
    expect(describeProblem(code)).toBe(text);
  });

  it("un code inconnu reste lisible tel quel", () => {
    expect(describeProblem("nouveau_motif:x")).toBe("nouveau_motif:x");
    expect(jobLabel("tache.inconnue")).toBe("tache.inconnue");
  });
});

describe("tailles", () => {
  it.each([
    [0, "0 octets"],
    [1023, "1 023 octets"],
    [1024, "1 Ko"],
    [470 * 1024 ** 2, "470 Mo"],
    [1.25 * 1024 ** 3, "1,3 Go"],
    [5000 * 1024 ** 4, "5 000 To"],
  ])("%s octets", (bytes, text) => {
    expect(formatBytes(bytes).replace(/\s/g, " ")).toBe(text);
  });

  it("compte en octets le trafic et le stockage, en nombre le reste", () => {
    const plain = (text: string) => text.replace(/\s/g, " ");
    expect(plain(formatMeter("bandwidth", "1073741824", "2147483648"))).toBe("1 Go sur 2 Go");
    expect(plain(formatMeter("credits", "5.50", "25.00"))).toBe("5,5 sur 25");
  });
});
