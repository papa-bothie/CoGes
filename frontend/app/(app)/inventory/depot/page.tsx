import type { Metadata } from "next";

import { DepotView } from "@/components/inventory/depot-view";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.depot.page.title };

/** La page Dépôt (prompt 49, point 7 ; ADR 0148). */
export default function DepotPage() {
  return <DepotView />;
}
