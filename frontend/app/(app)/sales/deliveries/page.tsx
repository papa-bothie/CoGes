import type { Metadata } from "next";
import { Suspense } from "react";

import { labels } from "@/lib/labels";

import { DeliveriesListView } from "./deliveries-list-view";

export const metadata: Metadata = { title: labels.deliveries.title };

export default function DeliveriesPage() {
  return (
    <Suspense>
      <DeliveriesListView />
    </Suspense>
  );
}
