import type { CompanySummary } from "@/lib/api/schema";
import { formatDate, formatDaysAgo } from "@/lib/format";

/** Dernière vente confirmée (ADR 0163) : la date et son ancienneté, ou « jamais ». */
export function LastSale({
  company,
}: {
  company: Pick<CompanySummary, "last_sale_at" | "days_since_last_sale">;
}) {
  if (!company.last_sale_at) return <>jamais</>;
  return (
    <>
      {formatDate(company.last_sale_at)}{" "}
      <span className="whitespace-nowrap text-encre-douce">
        ({formatDaysAgo(company.days_since_last_sale ?? 0)})
      </span>
    </>
  );
}
