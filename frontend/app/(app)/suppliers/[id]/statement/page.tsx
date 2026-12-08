import type { Metadata } from "next";

import { StatementView } from "@/components/people/statement-view";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.statement.supplier.title };

export default async function SupplierStatementPage({
  params,
}: PageProps<"/suppliers/[id]/statement">) {
  const { id } = await params;
  return <StatementView kind="supplier" personId={id} />;
}
