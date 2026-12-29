import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { labels } from "@/lib/labels";
import { renderWithClient } from "@/test/render";

import { CountView } from "./count-view";
import { CountsView } from "./counts-view";
import { NewCountForm } from "./new-count-form";
import { gapText } from "./shared";

const t = labels.stockCount;
const LINES = "/api/v1/stock-counts/{count_id}/lines";

let features: string[] = ["physical_inventory"];
let permissions: string[] = [];
let params = new URLSearchParams();
const push = vi.fn();
const replace = vi.fn((url: string) => {
  params = new URLSearchParams(url.split("?")[1] ?? "");
});

vi.mock("@/hooks/use-me", () => ({
  useMe: () => ({
    data: { company: { id: "boutique" }, user: { id: "awa" }, plan: { features } },
  }),
  useCompanyLocale: () => ({ currency: "XOF", timeZone: "Africa/Dakar" }),
}));
vi.mock("@/hooks/use-permission", () => ({
  usePermission: (code: string) => permissions.includes(code),
  Can: ({ permission, children }: { permission: string; children: React.ReactNode }) =>
    permissions.includes(permission) ? children : null,
}));
vi.mock("@/hooks/use-stock-places", () => ({
  useStockPlaces: () => ({ hasReserve: true, canUseReserve: true, loading: false }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  useSearchParams: () => params,
  usePathname: () => "/inventory/counts/c1",
}));

const COUNT = {
  id: "c1",
  count_no: "INV-000003",
  place: "store",
  status: "open",
  category_ids: [],
  category_names: [],
  print_expected: true,
  opened_at: "2026-12-29T09:00:00Z",
  opened_by_name: "Awa",
  closed_at: null as string | null,
  closed_by_name: null as string | null,
  line_count: 3,
  counted_count: 1,
};
const RIZ = {
  id: "l1",
  product_id: "riz",
  product_name: "Riz brisé 25 kg",
  sku: "ART-1",
  barcode: "6111234567890",
  unit: "sac",
  photo: null,
  category_id: null,
  category_name: null,
  place: "store",
  expected_qty: "10.000",
  counted_qty: "7.000",
  gap: "-3.000",
  gap_value: "-1800.00" as string | null,
  counted_at: "2026-12-29T10:00:00Z",
  counted_by_name: "Awa",
  remark: null,
  zeroed: false,
};
const TOTALS = {
  gap_count: 1,
  missing_count: 1,
  surplus_count: 0,
  missing_value: "1800.00" as string | null,
  surplus_value: "0.00" as string | null,
  unvalued_count: 0,
};

let count = COUNT;
let line = RIZ;
let totals = TOTALS;

vi.mock("@/lib/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  unwrap: async <T,>(promise: Promise<T>) => promise,
}));

beforeEach(() => {
  features = ["physical_inventory"];
  permissions = ["inventory:read", "inventory:count", "inventory:validate_count"];
  params = new URLSearchParams();
  count = COUNT;
  line = RIZ;
  totals = TOTALS;
  push.mockClear();
  replace.mockClear();
  localStorage.clear();
  vi.mocked(api.GET).mockReset();
  vi.mocked(api.POST).mockReset();
  vi.mocked(api.GET).mockImplementation((async (path: string) => {
    if (path === "/api/v1/stock-counts") {
      return { items: [count], page: 1, page_size: 20, total: 1 };
    }
    if (path === LINES) return { items: [line], page: 1, page_size: 50, total: 1, totals };
    if (path.endsWith("/entries")) return { items: [] };
    if (path === "/api/v1/categories") {
      return {
        items: [
          { id: "boissons", name: "Boissons", parent_id: null },
          { id: "lait", name: "Lait", parent_id: "boissons" },
        ],
        page: 1,
        page_size: 100,
        total: 2,
      };
    }
    return count;
  }) as never);
  vi.mocked(api.POST).mockImplementation((async () => ({
    ...line,
    counted_qty: "8.000",
    gap: "-2.000",
  })) as never);
});

describe("Inventaire (prompt 54, bloc I)", { timeout: 20_000 }, () => {
  it("écrit toujours le signe de l'écart", () => {
    expect(gapText("-3.000", "sac")).toBe("−3 sacs");
    expect(gapText("2.000", "sac")).toBe("+2 sacs");
    expect(gapText("0.000", "sac")).toMatch(/^0 sac/);
  });

  it("sans Business : la carte, l'historique lisible, pas de nouvel inventaire", async () => {
    features = [];
    renderWithClient(<CountsView />);
    expect(await screen.findByText("Disponible avec Business")).toBeInTheDocument();
    expect(await screen.findByText(t.name("3"))).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: t.create })).toBeNull();
  });

  it("repassée sur Pro, un inventaire ouvert ne peut qu'être abandonné", async () => {
    features = [];
    renderWithClient(<CountView countId="c1" />);
    expect(await screen.findByText(t.lockedOpen)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t.close.abandon })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t.close.validate })).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("ouvre un inventaire sur des catégories, dans le lieu choisi", async () => {
    vi.mocked(api.POST).mockResolvedValue({ ...COUNT, id: "c9" } as never);
    renderWithClient(<NewCountForm />);
    await userEvent.click(await screen.findByRole("button", { name: t.place.both }));
    await userEvent.click(await screen.findByRole("button", { name: t.form.some }));
    await userEvent.click(screen.getByRole("button", { name: t.form.submit }));
    expect(screen.getByRole("alert")).toHaveTextContent(t.form.noCategory);
    expect(api.POST).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("option", { name: "Boissons" }));
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: t.form.submit }));
    expect(api.POST).toHaveBeenCalledWith("/api/v1/stock-counts", {
      body: { place: "both", category_ids: ["boissons"], print_expected: false },
    });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/inventory/counts/c9"));
  });

  it("compte un article cherché : la quantité part à l'instant, l'écart s'annonce", async () => {
    renderWithClient(<CountView countId="c1" />);
    await userEvent.type(await screen.findByRole("combobox"), "riz");
    await userEvent.click(await screen.findByRole("option", { name: /Riz brisé/ }));
    expect(screen.getByText(t.entry.expected("10 sacs"))).toBeInTheDocument();

    const quantity = screen.getByLabelText(t.entry.quantityOf(RIZ.product_name));
    await userEvent.click(screen.getByRole("button", { name: t.entry.save }));
    expect(screen.getByRole("alert")).toHaveTextContent(t.entry.invalid);
    await userEvent.type(quantity, "8");
    await userEvent.click(screen.getByRole("button", { name: t.entry.save }));
    expect(api.POST).toHaveBeenCalledWith("/api/v1/stock-counts/{count_id}/entries", {
      params: { path: { count_id: "c1" } },
      body: { product_id: "riz", place: "store", qty: "8", remark: null, counted_at: undefined },
    });
    expect(await screen.findByRole("status")).toHaveTextContent(
      t.entry.savedGap(RIZ.product_name, "8 sacs", "−2 sacs"),
    );
    expect(screen.getByRole("combobox")).toHaveFocus();
  });

  it("compté plus tôt : l'heure demandée est celle de la boutique", async () => {
    renderWithClient(<CountView countId="c1" />);
    await userEvent.type(await screen.findByRole("combobox"), "riz");
    await userEvent.click(await screen.findByRole("option", { name: /Riz brisé/ }));
    await userEvent.type(screen.getByLabelText(t.entry.quantityOf(RIZ.product_name)), "0");
    await userEvent.click(screen.getByRole("button", { name: t.entry.earlier }));
    await userEvent.click(screen.getByRole("button", { name: t.entry.save }));
    expect(screen.getByRole("alert")).toHaveTextContent(t.sheet.whenMissing);
    await userEvent.type(screen.getByLabelText(t.sheet.whenLabel), "2026-12-29T09:30");
    await userEvent.click(screen.getByRole("button", { name: t.entry.save }));
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/stock-counts/{count_id}/entries",
      expect.objectContaining({
        body: expect.objectContaining({ qty: "0", counted_at: "2026-12-29T09:30:00.000Z" }),
      }),
    );
  });

  it("la douchette tape le code et Entrée : l'article s'ouvre", async () => {
    renderWithClient(<CountView countId="c1" />);
    await userEvent.type(await screen.findByRole("combobox"), "6111234567890{Enter}");
    expect(await screen.findByLabelText(t.entry.quantityOf(RIZ.product_name))).toBeInTheDocument();
    expect(api.GET).toHaveBeenCalledWith(
      LINES,
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({ search: "6111234567890" }),
        }),
      }),
    );
  });

  it("sans quantité attendue, celui qui compte ne la voit pas", async () => {
    count = { ...COUNT, print_expected: false };
    permissions = ["inventory:read", "inventory:count"];
    renderWithClient(<CountView countId="c1" />);
    await userEvent.type(await screen.findByRole("combobox"), "riz");
    await userEvent.click(await screen.findByRole("option", { name: /Riz brisé/ }));
    expect(screen.queryByText(/Attendu/)).toBeNull();
    expect(screen.queryByRole("button", { name: t.tabs.gaps })).toBeNull();
  });

  it("les écarts montrent leur valeur au gérant, et rien à qui ne la reçoit pas", async () => {
    params = new URLSearchParams("view=ecarts");
    const { unmount } = renderWithClient(<CountView countId="c1" />);
    expect(await screen.findByText(t.gaps.line("10 sacs", "7 sacs"))).toBeInTheDocument();
    expect(screen.getByText("−3 sacs")).toBeInTheDocument();
    expect(screen.getAllByText(/1\s800/).length).toBeGreaterThan(0);
    unmount();

    line = { ...RIZ, gap_value: null };
    totals = { ...TOTALS, missing_value: null, surplus_value: null };
    renderWithClient(<CountView countId="c1" />);
    expect(await screen.findByText("−3 sacs")).toBeInTheDocument();
    expect(screen.queryByText(/FCFA/)).toBeNull();
  });

  it("valide : les non comptés restent tels quels, sauf demande confirmée", async () => {
    params = new URLSearchParams("view=ecarts");
    renderWithClient(<CountView countId="c1" />);
    await userEvent.click(await screen.findByRole("button", { name: t.close.validate }));
    const dialog = within(await screen.findByRole("dialog"));
    const confirm = dialog.getByRole("button", { name: t.close.confirm });
    expect(dialog.getByRole("radio", { name: t.close.keep })).toBeChecked();
    await userEvent.click(dialog.getByRole("radio", { name: t.close.zero }));
    expect(confirm).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: t.close.zeroSure(2) }));
    await userEvent.click(confirm);
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/stock-counts/{count_id}/validate",
      expect.objectContaining({
        body: { zero_uncounted: true },
        headers: expect.objectContaining({ "Idempotency-Key": expect.any(String) }),
      }),
    );
  });

  it("un écart impossible nomme les articles à recompter", async () => {
    params = new URLSearchParams("view=ecarts");
    vi.mocked(api.POST).mockRejectedValue(
      new ApiError(409, "stock_count_recount_needed", "Recomptez.", {
        products: [{ line_id: "l1", name: "Riz brisé 25 kg", place: "store" }],
      }),
    );
    renderWithClient(<CountView countId="c1" />);
    await userEvent.click(await screen.findByRole("button", { name: t.close.validate }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: t.close.confirm }));
    const alert = await dialog.findByRole("alert");
    expect(alert).toHaveTextContent(t.close.recount);
    expect(alert).toHaveTextContent("Riz brisé 25 kg");
  });

  it("validé : le rapport, plus rien à saisir", async () => {
    count = {
      ...COUNT,
      status: "validated",
      closed_at: "2026-12-29T12:00:00Z",
      closed_by_name: "Awa",
    };
    renderWithClient(<CountView countId="c1" />);
    expect(await screen.findByRole("button", { name: t.report })).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: t.close.abandon })).toBeNull();
  });
});
