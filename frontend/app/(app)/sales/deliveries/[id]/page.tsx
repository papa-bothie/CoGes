import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { DeliveryDetailView } from "./delivery-detail-view";

export const metadata: Metadata = { title: labels.deliveries.title };

export default async function DeliveryPage({ params }: PageProps<"/sales/deliveries/[id]">) {
  const { id } = await params;
  return <DeliveryDetailView noteId={id} />;
}
