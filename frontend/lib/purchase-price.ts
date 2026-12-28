import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, multiplyDecimal } from "@/lib/decimal";

type StockLine = Pick<
  Schemas["StockLine"],
  "qty_on_hand" | "avg_cost" | "stock_value" | "cost_pending"
>;

/** Ce que la fenêtre de confirmation annonce avant d'écrire (ADR 0156). */
export interface StockRecount {
  qty: string;
  from: string;
  to: string;
  valueFrom: string;
  valueTo: string;
}

/**
 * Le stock sera-t-il recompté à ce prix d'achat ? Mêmes règles que le serveur, qui décide :
 * du stock, un coût connu, un prix d'achat vraiment changé (ou `force`, « Compter le stock à
 * 600 F »), et un coût moyen différent. Sinon `null` : le prix seul change.
 */
export function stockRecount(
  line: StockLine | undefined,
  costPrice: string | null | undefined,
  next: string | null,
  force = false,
): StockRecount | null {
  if (!line?.avg_cost || !next || line.cost_pending) return null;
  if (compareDecimal(line.qty_on_hand, "0") !== 1) return null;
  if (!force && costPrice && compareDecimal(next, costPrice) === 0) return null;
  if (compareDecimal(line.avg_cost, next) === 0) return null;
  return {
    qty: line.qty_on_hand,
    from: line.avg_cost,
    to: next,
    valueFrom: line.stock_value ?? multiplyDecimal(line.qty_on_hand, line.avg_cost) ?? "0",
    valueTo: multiplyDecimal(line.qty_on_hand, next) ?? "0",
  };
}
