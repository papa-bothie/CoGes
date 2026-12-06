import type { Metadata } from "next";

import { CostPendingView } from "@/components/inventory/purchase-cost";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.purchaseCost.listTitle };

/** « À compléter » : articles entrés sans prix d'achat, au gérant seul (ADR 0138). */
export default function CostPendingPage() {
  return <CostPendingView />;
}
