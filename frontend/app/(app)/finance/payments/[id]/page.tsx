import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { SupplierPaymentSlipView } from "./supplier-payment-slip-view";

export const metadata: Metadata = { title: labels.nav.finance };

export default async function SupplierPaymentSlipPage({
  params,
}: PageProps<"/finance/payments/[id]">) {
  const { id } = await params;
  return <SupplierPaymentSlipView settlementId={id} />;
}
