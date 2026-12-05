import { compareDecimal } from "@/lib/decimal";

/**
 * Prix d'achat et gain par article : au gérant seul (prompt 46, bloc G, ADR 0137).
 *
 * Le serveur n'envoie ni `cost_price`, ni `avg_cost`, ni `unit_cost` sans ce droit ; ces
 * fonctions décident de ce que l'écran **montre**, sans jamais afficher un tiret qui
 * laisserait croire qu'un coût existe mais manque.
 */
export const COSTS_READ = "costs:read";

/** Le coût d'un article à l'écran : le coût moyen s'il y a du stock, sinon le prix d'achat. */
export function articleCost(
  canSeeCosts: boolean,
  avgCost: string | null | undefined,
  costPrice: string | null | undefined,
): string | null {
  if (!canSeeCosts) return null;
  if (avgCost && compareDecimal(avgCost, "0") === 1) return avgCost;
  return costPrice ?? null;
}

export type RankMetric = "margin" | "quantity" | "revenue" | "days_since_last_sale";
export const RANKS: readonly RankMetric[] = [
  "margin",
  "quantity",
  "revenue",
  "days_since_last_sale",
];

/** Les classements de « Vos meilleurs articles » : « Gagné » au gérant seul. */
export function visibleRanks(canSeeCosts: boolean): readonly RankMetric[] {
  return canSeeCosts ? RANKS : RANKS.filter((metric) => metric !== "margin");
}
