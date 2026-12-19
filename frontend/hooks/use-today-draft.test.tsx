import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";

import { useTodayDraft } from "./use-today-draft";

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

const KEY = queryKeys.sales.list({ resume: true, timeZone: "Africa/Dakar" });

function wrapperFor(client: QueryClient) {
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  }
  return Wrapper;
}

beforeEach(() => vi.mocked(api.GET).mockReset());

describe("brouillon du jour repris par « Nouvelle vente » (ADR 0070, 0150)", () => {
  it("au retour, une liste gardée qui disait « aucun » ne décide pas : la relecture trouve le brouillon", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    // Première ouverture : aucun brouillon. Puis un article crée le brouillon d-1.
    client.setQueryData(KEY, { items: [], total: 0, page: 1, page_size: 1 });
    let answer!: (value: unknown) => void;
    vi.mocked(api.GET).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }) as never,
    );
    const { result } = renderHook(
      () => useTodayDraft({ enabled: true, timeZone: "Africa/Dakar" }),
      { wrapper: wrapperFor(client) },
    );
    expect(result.current).toEqual({ settled: false, draftId: null });
    answer({ items: [{ id: "d-1" }], total: 1, page: 1, page_size: 1 });
    await waitFor(() => expect(result.current).toEqual({ settled: true, draftId: "d-1" }));
  });

  it("sans brouillon du jour, la réponse lue dit « aucun »", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.mocked(api.GET).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 1 } as never);
    const { result } = renderHook(
      () => useTodayDraft({ enabled: true, timeZone: "Africa/Dakar" }),
      { wrapper: wrapperFor(client) },
    );
    await waitFor(() => expect(result.current).toEqual({ settled: true, draftId: null }));
  });
});
