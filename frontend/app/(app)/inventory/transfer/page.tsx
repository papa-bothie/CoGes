import type { Metadata } from "next";

import { TransferForm } from "@/components/inventory/transfer-form";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.depot.transfer.title };

export default async function TransferPage({ searchParams }: PageProps<"/inventory/transfer">) {
  const { product, from } = await searchParams;
  return (
    <TransferForm
      productId={typeof product === "string" ? product : undefined}
      fromDepot={from === "/inventory/depot"}
    />
  );
}
