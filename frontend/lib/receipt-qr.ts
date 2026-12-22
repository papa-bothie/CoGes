/**
 * QR code du ticket (prompt 51, bloc Q, ADR 0151) : le brouillon de l'écran Réglages et
 * le réglage envoyé au serveur (`settings.receipt_qr`). Mêmes règles que le serveur
 * (`app/core/receipt_qr.py`), qui revérifie tout : `https://` seulement, 300 caractères au
 * plus, numéro WhatsApp en chiffres (indicatif compris), phrase de 40 caractères au plus.
 */

export const QR_KINDS = ["none", "whatsapp", "google_review", "link"] as const;
export type QrKind = (typeof QR_KINDS)[number];

export const QR_URL_MAX = 300;
export const QR_CAPTION_MAX = 40;
/** L'indicatif prérempli : le Sénégal. */
export const QR_DEFAULT_PREFIX = "+221 ";

export type QrDraft = { kind: QrKind; number: string; url: string; caption: string };
export type QrSetting =
  | { kind: "none" }
  | { kind: "whatsapp"; number: string; caption?: string }
  | { kind: "google_review" | "link"; url: string; caption?: string };

function isKind(value: unknown): value is QrKind {
  return typeof value === "string" && (QR_KINDS as readonly string[]).includes(value);
}

/** Le brouillon depuis le réglage enregistré (ou rien : « Pas de QR code »). */
export function qrDraftOf(setting: unknown): QrDraft {
  const value = (setting ?? {}) as Record<string, unknown>;
  const kind = isKind(value.kind) ? value.kind : "none";
  const number = typeof value.number === "string" ? `+${value.number}` : QR_DEFAULT_PREFIX;
  return {
    kind,
    number,
    url: typeof value.url === "string" ? value.url : "",
    caption: typeof value.caption === "string" ? value.caption : "",
  };
}

/** Le numéro en chiffres seuls (« +221 77 123 45 67 » → « 221771234567 »), ou `null`. */
export function qrNumber(input: string): string | null {
  const digits = input
    .replace(/[\s.\-()]/g, "")
    .replace(/^\+/, "")
    .replace(/^00/, "");
  return /^[1-9]\d{7,14}$/.test(digits) ? digits : null;
}

/** Le lien vérifié, ou `null` : `https://` seulement, vers un site, sans espace. */
export function qrUrl(input: string): string | null {
  const url = input.trim();
  if (!url || url.length > QR_URL_MAX || /[\s\u0000-\u001f\u007f]/.test(url)) return null;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
  if (!parsed.hostname.includes(".")) return null;
  return url;
}

export type QrCheck = { setting: QrSetting; error: null } | { setting: null; error: string };

const ERRORS = {
  number: "Tapez le numéro WhatsApp avec son indicatif, par exemple +221 77 123 45 67.",
  url: "Collez un lien qui commence par https://.",
  caption: `La phrase ne peut pas dépasser ${QR_CAPTION_MAX} caractères.`,
};

/** Le réglage à envoyer, ou la raison en mots simples. */
export function qrSettingOf(draft: QrDraft): QrCheck {
  if (draft.kind === "none") return { setting: { kind: "none" }, error: null };
  const caption = draft.caption.trim();
  if (caption.length > QR_CAPTION_MAX) return { setting: null, error: ERRORS.caption };
  const withCaption = caption ? { caption } : {};
  if (draft.kind === "whatsapp") {
    const number = qrNumber(draft.number);
    return number
      ? { setting: { kind: "whatsapp", number, ...withCaption }, error: null }
      : { setting: null, error: ERRORS.number };
  }
  const url = qrUrl(draft.url);
  return url
    ? { setting: { kind: draft.kind, url, ...withCaption }, error: null }
    : { setting: null, error: ERRORS.url };
}

/** Le lien que portera le QR code, pour l'afficher sous l'aperçu. */
export function qrTarget(setting: QrSetting): string | null {
  if (setting.kind === "none") return null;
  return setting.kind === "whatsapp" ? `https://wa.me/${setting.number}` : setting.url;
}
