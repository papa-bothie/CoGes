"use client";

import { useQuery } from "@tanstack/react-query";

import { useMe } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { reserveState, type ReserveState } from "@/lib/locations";

/**
 * Les lieux de la boutique (Magasin, Réserve) et ce que son offre en permet (ADR 0148).
 * Sous la clé du stock : tout ce qui invalide le stock les relit aussi.
 */
export function useStockPlaces(): ReserveState & { loading: boolean } {
  const me = useMe();
  const allowed = usePermission("inventory:read");
  const locations = useQuery({
    queryKey: queryKeys.stock.locations,
    enabled: allowed,
    queryFn: () =>
      unwrap(api.GET("/api/v1/inventory/locations", { params: { query: { page_size: 100 } } })),
    staleTime: 60_000,
  });
  return {
    ...reserveState(locations.data?.items, me.data?.plan?.features),
    loading: locations.isPending && allowed,
  };
}
