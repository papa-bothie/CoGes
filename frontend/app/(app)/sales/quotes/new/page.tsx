import type { Metadata } from "next";

import { labels } from "@/lib/labels";

import { QuoteEditor } from "../quote-editor";

export const metadata: Metadata = { title: labels.quotes.newQuote };

export default function NewQuotePage() {
  return <QuoteEditor />;
}
