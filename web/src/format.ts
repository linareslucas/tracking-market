// French formatting helpers and labels.

const TZ = "Europe/Paris";

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("fr-FR", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return (
    d.toLocaleDateString("fr-FR", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" }) +
    " " +
    d.toLocaleTimeString("fr-FR", { timeZone: TZ, hour: "2-digit", minute: "2-digit" })
  );
}

export function daysLeft(iso: string | null | undefined): number | null {
  if (!iso) return null;
  return Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000);
}

export function fmtDeadline(iso: string | null | undefined): string {
  const d = daysLeft(iso);
  if (d === null) return "—";
  if (d < 0) return `${fmtDate(iso)} (passée)`;
  return `${fmtDate(iso)} · J-${d}`;
}

export function fmtMoney(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!(n > 0)) return "—"; // some buyers publish 0 instead of leaving the amount empty
  if (n >= 1_000_000) return `${(n / 1_000_000).toLocaleString("fr-FR", { maximumFractionDigits: 1 })} M€`;
  if (n >= 1_000) return `${Math.round(n / 1_000).toLocaleString("fr-FR")} k€`;
  return `${Math.round(n).toLocaleString("fr-FR")} €`;
}

export const TEAM_STATUSES: [string, string][] = [
  ["new", "Nouveau"],
  ["to_study", "À étudier"],
  ["go", "Go"],
  ["no_go", "No-go"],
  ["answered", "Répondu"],
  ["won", "Gagné"],
  ["lost", "Perdu"],
];
export const TEAM_STATUS_LABEL = Object.fromEntries(TEAM_STATUSES);

export const PROCEDURE_STATUS_LABEL: Record<string, string> = {
  open: "Ouverte",
  planned: "Pré-information",
  closed: "Clôturée",
  awarded: "Attribuée",
  cancelled: "Annulée",
  unsuccessful: "Infructueuse",
  relaunched: "Relancée",
};

export const NOTICE_TYPE_LABEL: Record<string, string> = {
  pin: "Pré-information",
  contract_notice: "Avis de marché",
  corrigendum: "Rectificatif",
  award: "Attribution",
  cancellation: "Annulation",
  modification: "Modification",
  other: "Autre",
};

export const PROCEDURE_TYPE_LABEL: Record<string, string> = {
  open: "Appel d'offres ouvert",
  restricted: "Appel d'offres restreint",
  negotiated: "Procédure négociée",
  negotiated_without_call: "Négociée sans publicité",
  adapted: "Procédure adaptée (MAPA)",
  competitive_dialogue: "Dialogue compétitif",
  concession: "Concession",
  innovation_partnership: "Partenariat d'innovation",
  other: "Autre",
};

export const RELATION_LABEL: Record<string, string> = { relaunch: "Relance", renewal: "Renouvellement" };

export const WEEKDAYS: [number, string][] = [
  [1, "lun."], [2, "mar."], [3, "mer."], [4, "jeu."], [5, "ven."], [6, "sam."], [7, "dim."],
];

export function scoreClass(score: number | null): string {
  if (score === null) return "score score-none";
  if (score >= 75) return "score score-high";
  if (score >= 50) return "score score-mid";
  return "score score-low";
}

// Links come from third-party data (buyer profile URLs are typed by buyers): only http(s),
// never javascript: or data: URLs.
export function safeUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}
