import type { Metadata } from "next";

import { CountsView } from "@/components/stock-counts/counts-view";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.stockCount.title };

/** Les inventaires physiques (prompt 54, bloc I, ADR 0157). */
export default function StockCountsPage() {
  return <CountsView />;
}
