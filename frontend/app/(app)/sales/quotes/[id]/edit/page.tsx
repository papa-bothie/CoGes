import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { QuoteEditor } from "../../quote-editor";

export const metadata: Metadata = { title: labels.quotes.title };

export default async function EditQuotePage({ params }: PageProps<"/sales/quotes/[id]/edit">) {
  const { id } = await params;
  return <QuoteEditor quoteId={id} />;
}
