import type { Metadata } from "next";

import { SalesTabs } from "@/components/sales/sales-tabs";
import { labels } from "@/lib/labels";

import { SaleEditor } from "../sale-editor";

export const metadata: Metadata = { title: labels.sales.newSale };

export default async function NewSalePage({ searchParams }: PageProps<"/sales/new">) {
  const { customer } = await searchParams;
  // La rangée « Ventes · Devis · Livraisons » aussi sur la caisse, où « Vendre » ouvre
  // d'abord (ADR 0136) : les devis et les livraisons à un appui, sans taper d'adresse.
  return (
    <div className="space-y-5">
      <div className="mx-auto w-full max-w-[1192px]">
        <SalesTabs />
      </div>
      <SaleEditor customerId={typeof customer === "string" ? customer : undefined} />
    </div>
  );
}
