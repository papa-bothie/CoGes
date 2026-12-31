import type { Metadata } from "next";
import { Suspense } from "react";

import { CountView } from "@/components/stock-counts/count-view";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.stockCount.title };

export default async function StockCountPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense>
      <CountView countId={id} />
    </Suspense>
  );
}
