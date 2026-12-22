// Thin fetch wrapper: same-origin cookies, CSRF header on every call, JSON in/out.

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export async function api<T = unknown>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const res = await fetch(path, {
    method: options.method ?? "GET",
    credentials: "same-origin",
    signal: options.signal,
    headers: {
      "X-Requested-With": "veille",
      ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401 && !path.startsWith("/api/auth/login")) {
    onUnauthorized?.();
  }
  if (!res.ok) {
    let message = `Erreur ${res.status}`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
      else if (Array.isArray(data.detail)) message = data.detail.map((d: { msg: string }) => d.msg).join(" ; ");
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// --- types (mirror of the API responses) -------------------------------------------------

export interface Me {
  id: number;
  email: string;
  name: string;
  is_admin: boolean;
  must_change_password: boolean;
  digest_enabled: boolean;
  digest_days: number[];
  digest_hour: number;
}

export interface SearchFilters {
  cpv: string[];
  departments: string[];
  regions: string[];
  amount_min: number | null;
  amount_max: number | null;
  procedure_types: string[];
  statuses: string[];
  buyers_include: string[];
  buyers_exclude: string[];
  min_days_left: number | null;
}

export interface SearchKeywords {
  any: string[];
  all: string[];
  exclude: string[];
}

export interface SavedSearch {
  id: number;
  owner_id: number;
  name: string;
  shared: boolean;
  active: boolean;
  nl_description: string | null;
  filters: SearchFilters;
  keywords: SearchKeywords;
  version: number;
  last_matched_at: string | null;
}

export interface FeedItem {
  id: number;
  title: string;
  buyer: string | null;
  status: string;
  deadline_at: string | null;
  estimated_value: string | null;
  departments: string[];
  cpv_main: string | null;
  url: string | null;
  first_matched_at: string;
  first_published_at: string | null;
  prefilter: Record<string, boolean>;
  score: number | null;
  summary: string | null;
  why: string | null;
  red_flags: string[];
  team_status: string;
  unread: boolean;
  favorite: boolean;
  feedback: boolean | null;
}

export interface FeaturedItem extends FeedItem {
  fit: number | null;
  fit_reason: string | null;
}

export interface Pick {
  id: number;
  title: string | null;
  buyer: string | null;
  status: string;
  deadline_at: string | null;
  estimated_value: string | null;
  departments: string[];
  day: string;
  rank: number;
  score: number;
  why: string;
  strengths: string[];
  watch: string[];
  evidence: { label: string; url: string | null }[];
  team_status: string;
  favorite: boolean;
}

export interface PicksResult {
  day: string | null;
  is_today: boolean;
  picks: Pick[];
  previous: Pick[];
  knowledge: { projects: number; contracts: number };
}

export interface ManagedUser {
  id: number;
  email: string;
  name: string;
  is_admin: boolean;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
  pending: boolean;
  invitation_expires_at: string | null;
}

export interface ExploreItem {
  id: number;
  title: string | null;
  buyer: string | null;
  status: string;
  deadline_at: string | null;
  estimated_value: string | null;
  departments: string[];
  first_published_at: string | null;
  excerpt: string;
  team_status: string;
  favorite: boolean;
}

export interface ExploreResult {
  terms: string[];
  excluded: string[];
  total: number;
  items: ExploreItem[];
}

export interface ProcedureDetail {
  id: number;
  title: string;
  description: string | null;
  status: string;
  deadline_at: string | null;
  first_published_at: string | null;
  last_updated_at: string | null;
  estimated_value: string | null;
  currency: string | null;
  procedure_type: string | null;
  contract_nature: string[];
  cpv: { code: string; label: string | null }[];
  departments: string[];
  url: string | null;
  buyer_profile_url: string | null;
  version: number;
  sources: { source: string; label: string; first_published_at: string | null; notice_count: number }[];
  notices: {
    id: number;
    source: string;
    source_label: string;
    source_notice_id: string;
    notice_type: string;
    published_at: string | null;
    title: string | null;
    url: string | null;
    deadline_at: string | null;
    estimated_value: string | null;
    changes: string[];
    award_outcome: string | null;
    link_method: string;
  }[];
  lots: { lot_key: string; title: string | null; description: string | null; cpv_main: string | null; estimated_value: string | null; nature: string | null }[];
  relations: { earlier: RelationBrief[]; later: RelationBrief[] };
  state: { status: string; assigned_to: number | null; updated_at: string | null };
  favorite: boolean;
  comments: { id: number; author: string; body: string; created_at: string; mine: boolean }[];
  matches: {
    search_id: number;
    search_name: string;
    score: number | null;
    summary: string | null;
    why: string | null;
    red_flags: string[];
    prefilter: Record<string, boolean>;
    still_matches: boolean;
  }[];
  awards: { supplier_name: string | null; supplier_siret: string | null; amount: string | null; award_date: string | null; lot_key: string | null; duration_months: number | null; source: string }[];
  buyer: null | {
    id: number;
    name: string;
    siret: string | null;
    city: string | null;
    department: string | null;
    legal_form: string | null;
    naf: string | null;
    procedure_count: number;
    past_contracts: { object: string | null; supplier_name: string | null; amount: string | null; notified_at: string | null; duration_months: number | null; estimated_end_date: string | null; cpv: string | null }[];
  };
}

export interface RelationBrief {
  id: number;
  title: string;
  status: string;
  deadline_at: string | null;
  buyer: string | null;
  kind: string;
}

/** Without a keyword, a CPV code or a target buyer, a search returns every open procedure. */
export function hasTopic(s: { filters: SearchFilters; keywords: SearchKeywords }): boolean {
  return [s.keywords.any, s.keywords.all, s.filters.cpv, s.filters.buyers_include].some((l) => (l ?? []).length > 0);
}
