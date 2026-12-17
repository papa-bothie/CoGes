import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { labels } from "@/lib/labels";
import { FEATURE_LABELS } from "@/lib/offres";

/**
 * Mots du dépôt (prompt 49, amendement du 17 décembre) : les lieux se disent « En boutique » et
 * « Au dépôt ». « réserve » et « magasin » ne paraissent plus dans aucun texte affiché ; les
 * codes internes (`store`, `reserve`), les tables, les routes et les ADR ne changent pas.
 */
// « reserve » sans accent ni majuscule est le code du lieu (`kind`, routes, ancres) : permis.
const OLD_WORDS = /(?<![\p{L}\p{N}_])(réserve|Réserve|RÉSERVE|Reserve|magasin|Magasin|MAGASIN)/u;

/** Les seuls textes permis, chacun pour une autre raison que le lieu du stock. */
const EXCEPTIONS: readonly RegExp[] = [
  // Les « réserves » qu'un client note sur un bon de livraison (ADR 0139) : rien à voir.
  /^Réserves sur la livraison/u,
  /^Réserves du client$/u,
  // « sans passer par un magasin d'applications » (vitrine, application installable).
  /magasin d'applications/u,
];

/** Chaque texte d'un objet de libellés ; une fonction est appelée avec des valeurs types. */
function texts(value: unknown, out: string[] = []): string[] {
  if (typeof value === "string") out.push(value);
  else if (typeof value === "function") {
    const args = Array.from({ length: value.length }, (_, index) => (index % 2 ? 2 : "X"));
    try {
      texts((value as (...a: unknown[]) => unknown)(...args), out);
    } catch {
      // Une fonction qui attend un autre type : son texte est vu par le balayage des sources.
    }
  } else if (Array.isArray(value)) value.forEach((item) => texts(item, out));
  else if (value && typeof value === "object")
    Object.values(value).forEach((item) => texts(item, out));
  return out;
}

function allowed(text: string): boolean {
  return !OLD_WORDS.test(text) || EXCEPTIONS.some((rule) => rule.test(text));
}

/** Les chaînes écrites dans le code servi (commentaires retirés), hors tests. */
function sourceStrings(root: string): string[] {
  const found: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) {
        walk(path);
        continue;
      }
      if (!/\.(ts|tsx)$/.test(name) || /\.test\.tsx?$/.test(name)) continue;
      const code = readFileSync(path, "utf8")
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/(^|[^:"'`])\/\/.*$/gm, "$1")
        .replace(/\{\/\*[\s\S]*?\*\/\}/g, "");
      for (const match of code.matchAll(/"([^"\n]*)"|`([^`]*)`|>([^<>{}\n]+)</g)) {
        const text = (match[1] ?? match[2] ?? match[3] ?? "").replace(/\$\{[^}]*\}/g, "");
        if (OLD_WORDS.test(text)) found.push(`${path}: ${text.trim()}`);
      }
    }
  };
  walk(root);
  return found;
}

describe("vocabulaire du dépôt (amendement du 17 décembre)", () => {
  it("aucun libellé ne dit « réserve » ni « magasin »", () => {
    const wrong = [...texts(labels), ...Object.values(FEATURE_LABELS)].filter(
      (text) => !allowed(text),
    );
    expect(wrong).toEqual([]);
  });

  it("aucun texte écrit dans les écrans non plus", () => {
    const root = join(__dirname, "..");
    const wrong = ["app", "components", "lib", "content"]
      .flatMap((dir) => sourceStrings(join(root, dir)))
      .filter((line) => !allowed(line.slice(line.indexOf(": ") + 2)));
    expect(wrong).toEqual([]);
  });
});
