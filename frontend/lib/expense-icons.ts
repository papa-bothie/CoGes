import {
  Droplet,
  Ellipsis,
  House,
  Landmark,
  Megaphone,
  Receipt,
  Shield,
  ShoppingBag,
  Smartphone,
  Sparkles,
  Truck,
  User,
  Utensils,
  Wrench,
  Zap,
  type LucideIcon,
} from "lucide-react";

import type { Schemas } from "@/lib/api/schema";

export type ExpenseIconKey = Schemas["ExpenseIcon"];

/**
 * Les quinze icônes qu'on choisit pour un type de dépense (prompt 51, bloc D ; retouche du
 * 23 décembre 2026, ADR 0151), dans l'ordre de la grille. Le catalogue est fermé : le serveur
 * refuse toute autre clé.
 */
export const EXPENSE_ICONS: Readonly<Record<ExpenseIconKey, LucideIcon>> = {
  droplet: Droplet,
  zap: Zap,
  house: House,
  utensils: Utensils,
  truck: Truck,
  user: User,
  smartphone: Smartphone,
  wrench: Wrench,
  shopping_bag: ShoppingBag,
  receipt: Receipt,
  landmark: Landmark,
  megaphone: Megaphone,
  sparkles: Sparkles,
  shield: Shield,
  ellipsis: Ellipsis,
};

export const EXPENSE_ICON_KEYS = Object.keys(EXPENSE_ICONS) as ExpenseIconKey[];

/** Ce que le nom laisse deviner (ADR 0073) : seulement une **valeur de départ** à choisir. */
const RULES: readonly [RegExp, ExpenseIconKey][] = [
  [/loyer|bail|location/, "house"],
  [/[ée]lectricit|courant|senelec|lumi[eè]re/, "zap"],
  [/\beau\b|sen.?eau|sde\b/, "droplet"],
  [/transport|taxi|carburant|essence|livraison|voiture/, "truck"],
  [/salaire|paie|employ|personnel/, "user"],
  [/t[ée]l[ée]phone|internet|cr[ée]dit|forfait|wifi/, "smartphone"],
  [/r[ée]paration|entretien|travaux|maintenance/, "wrench"],
  [/taxe|imp[oô]t|patente|douane|tva/, "receipt"],
  [/repas|nourriture|cantine|d[ée]jeuner/, "utensils"],
  [/fourniture|emballage|sachet|papeterie|achat/, "shopping_bag"],
  [/banque|bancaire|agios/, "landmark"],
  [/publicit|affiche|\bpub\b|marketing/, "megaphone"],
  [/nettoyage|m[ée]nage|propret/, "sparkles"],
  [/s[ée]curit|gardien|assurance/, "shield"],
];

/** Icône proposée d'après le nom ; « … » quand rien ne s'en déduit. */
export function guessExpenseIcon(name: string): ExpenseIconKey {
  const key = name.toLocaleLowerCase("fr-FR");
  return RULES.find(([pattern]) => pattern.test(key))?.[1] ?? "ellipsis";
}

/** Icône d'un type : celle qu'il porte, sinon la proposition tirée du nom (anciens types). */
export function expenseIcon(name: string, icon?: ExpenseIconKey | null): LucideIcon {
  return EXPENSE_ICONS[icon ?? guessExpenseIcon(name)];
}

const collator = new Intl.Collator("fr-FR", { sensitivity: "base", numeric: true });

/** « Autre » et « Autres » ferment toujours la liste. */
function isOther(name: string): boolean {
  const trimmed = name.trim();
  return collator.compare(trimmed, "Autre") === 0 || collator.compare(trimmed, "Autres") === 0;
}

/** Types par ordre alphabétique (« Électricité » avec les E), « Autre » en dernier. */
export function sortExpenseTypes<T extends { name: string }>(types: readonly T[]): T[] {
  return [...types].sort(
    (a, b) => Number(isOther(a.name)) - Number(isOther(b.name)) || collator.compare(a.name, b.name),
  );
}
