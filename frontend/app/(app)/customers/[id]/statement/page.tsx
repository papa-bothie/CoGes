import type { Metadata } from "next";

import { StatementView } from "@/components/people/statement-view";
import { labels } from "@/lib/labels";

export const metadata: Metadata = { title: labels.statement.title };

export default async function CustomerStatementPage({
  params,
}: PageProps<"/customers/[id]/statement">) {
  const { id } = await params;
  return <StatementView kind="customer" personId={id} />;
}
