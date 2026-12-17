import type { Metadata } from "next";

import { DeliveryForm } from "@/components/inventory/delivery-form";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.stockScreens.delivery.title };

export default async function ReceivePage({ searchParams }: PageProps<"/inventory/receive">) {
  const { product, supplier, place, qty } = await searchParams;
  return (
    <DeliveryForm
      productId={typeof product === "string" ? product : undefined}
      supplierId={typeof supplier === "string" ? supplier : undefined}
      place={place === "reserve" || place === "store" ? place : undefined}
      qty={typeof qty === "string" ? qty : undefined}
    />
  );
}
