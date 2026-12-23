import type { Schemas } from "@/lib/api/schema";
import { sortExpenseTypes } from "@/lib/expense-icons";
import { typedAmount } from "@/lib/payment-amount";

type Category = Schemas["ExpenseCategoryRead"];

/** Au plus 4 tuiles : au-delà, les autres types sont dans « Autre type ▾ » (ADR 0151). */
export const MAX_TILES = 4;

/** Plus grand montant que tient la base (`numeric(14,2)`), en francs entiers. */
export const MAX_EXPENSE = 999_999_999_999n;

/** Les types du formulaire : visibles seulement, dans l'ordre de création. */
export function formTypes(categories: readonly Category[]): Category[] {
  return categories
    .filter((category) => !category.hidden)
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.name.localeCompare(b.name, "fr"));
}

/**
 * Les tuiles et le reste. Avec 4 types ou moins, tous en tuiles, dans l'ordre de création.
 * Au-delà, les 4 plus utilisés sur 90 jours (à égalité, le plus ancien) en tuiles, les
 * autres dans la liste, par ordre alphabétique avec « Autre » en dernier.
 */
export function splitTypes(categories: readonly Category[]): {
  tiles: Category[];
  others: Category[];
} {
  const visible = formTypes(categories);
  if (visible.length <= MAX_TILES) return { tiles: visible, others: [] };
  const ranked = [...visible].sort((a, b) => b.uses_90d - a.uses_90d);
  const tiles = ranked.slice(0, MAX_TILES);
  const kept = new Set(tiles.map((category) => category.id));
  // « Autre type ▾ » : par ordre alphabétique, « Autre » en dernier (retouche du 23 décembre).
  return { tiles, others: sortExpenseTypes(visible.filter((category) => !kept.has(category.id))) };
}

export type MissingReason = "type" | "amount" | "too_big" | null;

/** Pourquoi le bouton reste grisé : la première chose qui manque, sinon rien. */
export function missingReason(categoryId: string | undefined, amount: string): MissingReason {
  if (!categoryId) return "type";
  const value = typedAmount(amount);
  if (value <= 0n) return "amount";
  if (value > MAX_EXPENSE) return "too_big";
  return null;
}
