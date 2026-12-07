import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { StatementView } from "./statement-view";

export const metadata: Metadata = { title: labels.statement.title };

export default async function CustomerStatementPage({
  params,
}: PageProps<"/customers/[id]/statement">) {
  const { id } = await params;
  return <StatementView customerId={id} />;
}
