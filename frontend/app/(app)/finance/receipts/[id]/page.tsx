import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { SettlementReceiptView } from "./settlement-receipt-view";

export const metadata: Metadata = { title: labels.nav.finance };

export default async function SettlementReceiptPage({
  params,
}: PageProps<"/finance/receipts/[id]">) {
  const { id } = await params;
  return <SettlementReceiptView settlementId={id} />;
}
