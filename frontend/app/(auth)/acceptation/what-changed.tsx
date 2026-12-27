"use client";

import { useMe } from "@/hooks/use-me";
import { labels } from "@/lib/labels";

/**
 * Ce qui change dans la version courante, en une phrase (ADR 0153) : pour qui en avait déjà
 * accepté une autre. À la première acceptation, il n'y a rien à comparer.
 */
export function WhatChanged() {
  const { data } = useMe();
  if (!data?.user.must_accept_legal || !data.user.legal_accepted_version) return null;
  return (
    <p className="rounded-champ bg-ventes-teinte px-4 py-3.5 font-bold text-marque">
      {labels.legal.acceptance.changes}
    </p>
  );
}
