"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { dayStartIso } from "@/lib/format/zoned";
import { todayIn } from "@/lib/period";

/**
 * Le brouillon du jour de la personne connectée, que « Nouvelle vente » reprend (ADR 0070).
 *
 * `settled` ne passe à vrai que sur une réponse lue **après l'ouverture** de l'écran : au
 * retour par « Vendre », la liste gardée en cache peut dater d'avant le brouillon créé
 * entre-temps et dirait « aucun » à tort (ADR 0150, compléments du 19 décembre 2026).
 */
export function useTodayDraft({ enabled, timeZone }: { enabled: boolean; timeZone: string }) {
  const query = useQuery({
    queryKey: queryKeys.sales.list({ resume: true, timeZone }),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/sales", {
          params: {
            query: {
              status: "draft",
              mine: true,
              // Le brouillon d'un devis se rouvre depuis le devis, jamais par « Nouvelle vente ».
              from_quote: false,
              date_from: dayStartIso(todayIn(timeZone), timeZone) ?? undefined,
              page_size: 1,
            },
          },
        }),
      ),
    enabled,
    staleTime: 0,
  });
  const settled = query.isFetchedAfterMount && (Boolean(query.data) || query.isError);
  return { settled, draftId: settled ? (query.data?.items[0]?.id ?? null) : null };
}
