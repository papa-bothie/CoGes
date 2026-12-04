/**
 * PDF d'une pièce de vente (prompt 35, bloc T, ADR 0113) : téléchargé par l'API avec le jeton
 * dans l'en-tête (jamais dans une URL), puis enregistré ou partagé.
 *
 * Partager : l'API Web Share avec fichier (`navigator.share({ files })`) quand le téléphone la
 * prend en charge — WhatsApp, e-mail, etc. ; sinon le PDF est téléchargé et l'appelant ouvre
 * son repli (le lien WhatsApp avec le texte du reçu).
 */
import { toApiError } from "@/lib/api/errors";
import { attachmentName, saveBlob } from "@/lib/files";

export type SharedPdf = { blob: Blob; filename: string };
export type ShareOutcome = "shared" | "downloaded" | "cancelled";

/** Le PDF en `File`, sous le nom que le serveur lui donne (`Content-Disposition`). */
export function pdfFile({ blob, filename }: SharedPdf): File {
  return new File([blob], filename, { type: "application/pdf" });
}

/** Sait-on partager un PDF ici ? Vérifié au clic, avant tout `await` (fenêtres bloquées). */
export function canSharePdf(): boolean {
  if (typeof File === "undefined") return false;
  return canShareFile(new File([""], "piece.pdf", { type: "application/pdf" }));
}

/** Le téléphone sait-il partager ce fichier ? */
export function canShareFile(file: File): boolean {
  if (typeof navigator === "undefined" || typeof navigator.share !== "function") return false;
  try {
    return navigator.canShare?.({ files: [file] }) ?? false;
  } catch {
    return false;
  }
}

/**
 * Partage le PDF si possible, sinon le télécharge. Un partage annulé par la personne n'est
 * pas une erreur ; tout autre échec du partage retombe sur le téléchargement.
 */
export async function sharePdf(
  pdf: SharedPdf,
  { title, text }: { title: string; text?: string },
): Promise<ShareOutcome> {
  const file = pdfFile(pdf);
  if (canShareFile(file)) {
    try {
      await navigator.share({ files: [file], title, text });
      return "shared";
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return "cancelled";
    }
  }
  saveBlob(pdf.blob, pdf.filename);
  return "downloaded";
}

/** Lit un PDF de l'API en blob et garde le nom donné par le serveur. */
export async function pdfFromResponse(
  result: { data?: unknown; error?: unknown; response: Response },
  fallbackName: string,
): Promise<SharedPdf> {
  const { data, error, response } = result;
  if (!response.ok || !(data instanceof Blob)) throw toApiError(response.status, error);
  return {
    blob: data,
    filename: attachmentName(response.headers.get("Content-Disposition"), fallbackName),
  };
}

export type PrintOutcome = ShareOutcome | "printed";

/** Un téléphone ou une tablette : pointeur tactile, sans souris. */
export function isTouchDevice(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches;
}

/** Délai au-delà duquel le cadre d'impression est abandonné (téléchargement à la place). */
export const PRINT_FRAME_TIMEOUT_MS = 15_000;
/** Le cadre reste le temps de la boîte d'impression ; le suivant le remplace. */
const PRINT_FRAME_LIFETIME_MS = 10 * 60_000;
const PRINT_FRAME_ID = "coges-print-frame";

/**
 * Imprime un PDF « directement » (retouches du lot 45, ADR 0136) :
 *
 * - **téléphone** (pointeur tactile qui sait partager un fichier) : le partage du système,
 *   d'où l'on choisit « Imprimer » (ou l'imprimante Bluetooth) ;
 * - **ordinateur** : le PDF dans un cadre caché (`blob:` de la page, `frame-src 'self' blob:`),
 *   puis la boîte d'impression du navigateur ;
 * - si le navigateur refuse : le PDF est téléchargé, rien n'est perdu.
 */
export async function printPdf(
  pdf: SharedPdf,
  { title, text }: { title: string; text?: string },
): Promise<PrintOutcome> {
  if (isTouchDevice() && canShareFile(pdfFile(pdf))) return sharePdf(pdf, { title, text });
  try {
    await printInFrame(pdf.blob);
    return "printed";
  } catch {
    saveBlob(pdf.blob, pdf.filename);
    return "downloaded";
  }
}

/** Charge le PDF dans un cadre caché et ouvre son impression. */
export function printInFrame(blob: Blob): Promise<void> {
  document.getElementById(PRINT_FRAME_ID)?.dispatchEvent(new Event("coges:dispose"));
  const url = URL.createObjectURL(blob);
  const frame = document.createElement("iframe");
  frame.id = PRINT_FRAME_ID;
  frame.title = "Impression";
  frame.tabIndex = -1;
  frame.setAttribute("aria-hidden", "true");
  // Ni `display: none` ni taille nulle : certains lecteurs PDF ne se chargent pas alors.
  frame.style.cssText =
    "position:fixed;right:0;bottom:0;width:1px;height:1px;border:0;opacity:0;pointer-events:none";
  let timer: ReturnType<typeof setTimeout> | undefined;
  const dispose = () => {
    clearTimeout(timer);
    frame.remove();
    URL.revokeObjectURL(url);
  };
  frame.addEventListener("coges:dispose", dispose, { once: true });
  return new Promise<void>((resolve, reject) => {
    timer = setTimeout(() => {
      dispose();
      reject(new Error("print_frame_timeout"));
    }, PRINT_FRAME_TIMEOUT_MS);
    frame.addEventListener(
      "load",
      () => {
        clearTimeout(timer);
        try {
          const view = frame.contentWindow;
          if (!view) throw new Error("print_frame_unavailable");
          view.focus();
          view.print();
          timer = setTimeout(dispose, PRINT_FRAME_LIFETIME_MS);
          resolve();
        } catch (error) {
          dispose();
          reject(error);
        }
      },
      { once: true },
    );
    frame.src = url;
    document.body.appendChild(frame);
  });
}
