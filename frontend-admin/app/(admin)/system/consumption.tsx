"use client";

import { useEffect, useState, type ReactNode } from "react";

import { Notice } from "@/components/ui";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import type { PlatformUsage } from "@/lib/api/schema";
import { formatDate, formatDateTime } from "@/lib/format";
import { barHeight } from "@/lib/stats";
import { BASIS_LABELS, formatBytes, formatMeter, monthLabel, shortMonthLabel } from "@/lib/system";

const CARD = "rounded border border-trait bg-surface p-3";
/** Le graphique reste lisible à 360 px ; le tableau garde tous les mois. */
const MONTHS_DRAWN = 12;

type Latest = NonNullable<PlatformUsage["latest"]>;

/** Un pourcentage et sa barre. Au-dessus du seuil : un mot, pas seulement une couleur. */
function Gauge({ percent, threshold }: { percent: number; threshold: number }) {
  const over = percent >= threshold;
  return (
    <>
      <span className={`text-2xl font-bold tabular-nums ${over ? "text-danger" : ""}`}>
        {Math.floor(percent)} %
      </span>
      {over && <span className="ml-2 font-semibold text-danger">Seuil dépassé</span>}
      <span aria-hidden="true" className="mt-1 block h-2 overflow-hidden rounded-full bg-trait">
        <span
          className={`block h-full rounded-full ${over ? "bg-danger" : "bg-accent"}`}
          style={{ width: `${Math.min(100, percent)}%` }}
        />
      </span>
      <span className="mt-1 block text-sm text-encre-douce">Alerte à {threshold} %</span>
    </>
  );
}

function Muted({ children }: { children: ReactNode }) {
  return <span className="block text-sm text-encre-douce">{children}</span>;
}

function Cloudinary({ latest, threshold }: { latest: Latest; threshold: number }) {
  const { cloudinary } = latest;
  if (cloudinary.state === "not_configured") return <>Non configuré</>;
  if (cloudinary.state === "unavailable" || cloudinary.percent === null) {
    return (
      <>
        Mesure impossible
        <Muted>Cloudinary n&apos;a pas répondu le {formatDateTime(latest.measured_at)}</Muted>
      </>
    );
  }
  const basis = cloudinary.basis ?? "";
  return (
    <>
      <Gauge percent={Number(cloudinary.percent)} threshold={threshold} />
      <Muted>
        {cloudinary.used !== null &&
          cloudinary.limit !== null &&
          `${formatMeter(basis, cloudinary.used, cloudinary.limit)} · `}
        {BASIS_LABELS[basis] ?? basis}
      </Muted>
      <Muted>Chiffres du {formatDate(cloudinary.as_of ?? latest.measured_at)}</Muted>
    </>
  );
}

function Months({ months }: { months: PlatformUsage["months"] }) {
  const drawn = months.slice(-MONTHS_DRAWN);
  const max = Math.max(...drawn.map((month) => month.database_bytes));
  return (
    <div className="space-y-2">
      <h3 className="font-semibold">Taille de la base, mois par mois</h3>
      <div className="rounded border border-trait bg-surface px-3 pt-3 pb-2" aria-hidden="true">
        <div className="flex h-32 items-end gap-1">
          {drawn.map((month) => (
            <div
              key={month.day}
              title={`${monthLabel(month.day)} : ${formatBytes(month.database_bytes)}`}
              className="flex h-full flex-1 flex-col items-center justify-end"
            >
              <div
                className="w-full max-w-16 rounded-t bg-accent"
                style={{ height: `${barHeight(month.database_bytes, max)}%` }}
              />
            </div>
          ))}
        </div>
        <div className="mt-1 flex gap-1 border-t border-trait pt-1 text-xs text-encre-douce">
          {drawn.map((month, index) => (
            <span key={month.day} className="min-w-0 flex-1 truncate text-center">
              {drawn.length <= 6 || index % 2 === 0 ? shortMonthLabel(month.day) : ""}
            </span>
          ))}
        </div>
      </div>
      <div className="overflow-x-auto rounded border border-trait bg-surface">
        <table className="w-full text-left">
          <caption className="sr-only">Taille de la base au premier relevé de chaque mois</caption>
          <thead className="border-b border-trait text-sm text-encre-douce">
            <tr>
              <th scope="col" className="px-3 py-2">
                Relevé du
              </th>
              <th scope="col" className="px-3 py-2 text-right">
                Taille
              </th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {[...months].reverse().map((month) => (
              <tr key={month.day} className="border-b border-trait last:border-0">
                <th scope="row" className="px-3 py-1.5 font-normal">
                  {formatDate(month.day)}
                </th>
                <td className="px-3 py-1.5 text-right">{formatBytes(month.database_bytes)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Tables({ latest }: { latest: Latest }) {
  return (
    <div className="space-y-2">
      <h3 className="font-semibold">Plus grosses tables, le {formatDate(latest.measured_at)}</h3>
      <div className="overflow-x-auto rounded border border-trait bg-surface">
        <table className="w-full text-left">
          <thead className="border-b border-trait text-sm text-encre-douce">
            <tr>
              <th scope="col" className="px-3 py-2">
                Table
              </th>
              <th scope="col" className="px-3 py-2 text-right">
                Taille
              </th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {latest.largest_tables.map((table) => (
              <tr key={table.name} className="border-b border-trait last:border-0">
                <th scope="row" className="px-3 py-1.5 font-mono text-sm font-normal break-all">
                  {table.name}
                </th>
                <td className="px-3 py-1.5 text-right whitespace-nowrap">
                  {formatBytes(table.size_bytes)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const EMAIL_MISSING = {
  address: "Aucune alerte ne part par e-mail : il manque l'adresse de l'équipe",
  smtp: "Aucune alerte ne part par e-mail : l'envoi d'e-mails n'est pas réglé",
} as const;
const EMAIL_SETTING = {
  address: "COGES_PLATFORM_ALERT_EMAIL",
  smtp: "COGES_SMTP_HOST",
} as const;

/** Consommation relevée chaque matin et alertes en cours (ADR 0164). */
export function Consumption() {
  const [usage, setUsage] = useState<PlatformUsage | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Une lecture suffit : le relevé ne change qu'une fois par jour.
  useEffect(() => {
    let alive = true;
    unwrap(api.GET("/api/v1/platform/system/usage")).then(
      (result) => alive && (setUsage(result), setError(null)),
      (caught: unknown) => alive && setError(errorMessage(caught)),
    );
    return () => {
      alive = false;
    };
  }, []);

  const latest = usage?.latest;
  return (
    <section aria-labelledby="titre-consommation" className="space-y-4">
      <div>
        <h2 id="titre-consommation" className="text-lg font-bold">
          Consommation
        </h2>
        {latest && (
          <p className="text-encre-douce">
            Relevée le {formatDateTime(latest.measured_at)}, chaque matin à 7 h
          </p>
        )}
      </div>
      {error && <Notice tone="danger">{error}</Notice>}
      {usage?.email_missing && (
        <p className="rounded bg-attention-teinte px-3 py-2 text-attention">
          {EMAIL_MISSING[usage.email_missing]} (<code>{EMAIL_SETTING[usage.email_missing]}</code>).
        </p>
      )}
      {usage && usage.alerts.length > 0 && (
        <div className="rounded bg-danger-teinte px-3 py-2 text-danger">
          <h3 className="font-semibold">Alertes en cours</h3>
          <ul className="list-disc pl-5">
            {usage.alerts.map((alert) => (
              <li key={alert.key}>
                {alert.detail} Depuis le {formatDateTime(alert.opened_at)}.
              </li>
            ))}
          </ul>
        </div>
      )}
      {usage && !latest && (
        <p className="text-encre-douce">Premier relevé demain matin, à 7 h (heure de Dakar).</p>
      )}
      {usage && latest && (
        <>
          <dl className="grid gap-3 sm:grid-cols-3">
            <div className={CARD}>
              <dt className="font-semibold">Photos (Cloudinary)</dt>
              <dd>
                <Cloudinary latest={latest} threshold={usage.cloudinary_threshold} />
              </dd>
            </div>
            <div className={CARD}>
              <dt className="font-semibold">Base de données</dt>
              <dd>
                <span className="text-2xl font-bold tabular-nums">
                  {formatBytes(latest.database_bytes)}
                </span>
                <Muted>Mesurée le {formatDate(latest.measured_at)}</Muted>
              </dd>
            </div>
            <div className={CARD}>
              <dt className="font-semibold">Disque du serveur</dt>
              <dd>
                {latest.disk ? (
                  <>
                    <Gauge percent={latest.disk.percent} threshold={usage.disk_threshold} />
                    <Muted>
                      {formatBytes(latest.disk.free_bytes)} libres sur{" "}
                      {formatBytes(latest.disk.total_bytes)}
                    </Muted>
                    <Muted>Mesuré le {formatDate(latest.measured_at)}</Muted>
                  </>
                ) : (
                  <>
                    Mesure impossible
                    <Muted>
                      À lire sur le serveur avec <code>check.sh</code>
                    </Muted>
                  </>
                )}
              </dd>
            </div>
          </dl>
          <div className="grid gap-4 lg:grid-cols-2">
            <Months months={usage.months} />
            <Tables latest={latest} />
          </div>
        </>
      )}
    </section>
  );
}
