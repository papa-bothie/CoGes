import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { QuoteDetailView } from "./quote-detail-view";

export const metadata: Metadata = { title: labels.quotes.title };

export default async function QuotePage({ params }: PageProps<"/sales/quotes/[id]">) {
  const { id } = await params;
  return <QuoteDetailView quoteId={id} />;
}
