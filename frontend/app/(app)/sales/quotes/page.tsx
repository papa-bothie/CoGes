import type { Metadata } from "next";
import { Suspense } from "react";

import { labels } from "@/lib/labels";

import { QuotesListView } from "./quotes-list-view";

export const metadata: Metadata = { title: labels.quotes.title };

export default function QuotesPage() {
  return (
    <Suspense>
      <QuotesListView />
    </Suspense>
  );
}
