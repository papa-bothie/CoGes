import type { Metadata } from "next";

import { NewCountForm } from "@/components/stock-counts/new-count-form";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.stockCount.create };

export default function NewStockCountPage() {
  return <NewCountForm />;
}
