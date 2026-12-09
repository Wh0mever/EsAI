// Server-side content fetchers for the EsAI blog and dynamic site settings.
//
// These run inside React Server Components (blog list/detail) and during
// `generateMetadata`, so they must NOT depend on the browser (`window`,
// `js-cookie`). The API base is resolved from NEXT_PUBLIC_SITE_URL and falls
// back to the canonical SITE_URL. Every helper is best-effort: on any error or
// non-OK response it returns an empty/`null` result so the page can render a
// graceful empty state instead of crashing the build. The exception is
// `loadArticle` (the article page): it tells a missing article (404) from an API
// failure, so a temporary failure is not served to search engines as a 404.

import { SITE_URL } from "@/lib/seo/site";

/** Absolute origin used to reach the Django API from the server. */
function apiOrigin(): string {
  const env = (process.env.NEXT_PUBLIC_SITE_URL || "").replace(/\/$/, "");
  return env || SITE_URL;
}

/** Build an absolute API URL: `<origin>/api/<path>`. */
function apiUrl(path: string): string {
  const clean = path.replace(/^\/+/, "");
  return `${apiOrigin()}/api/${clean}`;
}

/** A single blog article as returned by `/api/content/articles/`. */
export type Article = {
  id?: number | string;
  slug: string;
  title?: string;
  excerpt?: string;
  /** Markdown (preferred) or HTML body of the article. */
  content?: string;
  cover?: string;
  image?: string;
  author?: string;
  date?: string;
  published_at?: string;
  created_at?: string;
  updated_at?: string;
  // SEO meta (optional; falls back to title/excerpt).
  meta_title?: string;
  meta_description?: string;
  tags?: string[];
  [key: string]: any;
};

/** Dynamic site settings (footer/contacts) from `/api/content/site-settings/`. */
export type SiteSettings = {
  email?: string;
  phone?: string;
  address?: string;
  telegram?: string;
  instagram?: string;
  facebook?: string;
  twitter?: string;
  [key: string]: any;
};

const REVALIDATE = 300; // seconds — ISR window for content endpoints

/** Ответы, которые стоит повторить: лимит запросов, сбой прокси или Cloudflare. */
const RETRY_STATUS = new Set([429, 500, 502, 503, 504, 520, 521, 522, 523, 524]);
const RETRY_DELAY_MS = 500;
const RETRY_TIMEOUT_MS = 8000;

/** status 0 — сеть оборвалась или пришёл не JSON (страница ошибки прокси). */
type JsonResult<T> = { ok: true; data: T } | { ok: false; status: number };

async function fetchJsonOnce<T>(url: string, retry: boolean): Promise<JsonResult<T>> {
  try {
    const res = await fetch(url, {
      headers: { Accept: "application/json" },
      next: { revalidate: REVALIDATE },
      // Повтор — с signal: одинаковые запросы за один рендер Next склеивает и вернул бы
      // тот же неудачный ответ, а запрос с signal он не склеивает.
      ...(retry ? { signal: AbortSignal.timeout(RETRY_TIMEOUT_MS) } : {}),
    });
    if (!res.ok) return { ok: false, status: res.status };
    const ct = res.headers.get("content-type") || "";
    if (!ct.includes("application/json")) return { ok: false, status: 0 };
    return { ok: true, data: (await res.json()) as T };
  } catch {
    return { ok: false, status: 0 };
  }
}

/**
 * GET к API с одним повтором при временном сбое. Страницы блога рисует сервер Next,
 * и все его запросы приходят в API с одного адреса: короткий всплеск (обход блога
 * поисковиком) раньше упирался в лимит, и статья пропадала со страницы.
 */
async function fetchJson<T>(url: string): Promise<JsonResult<T>> {
  const first = await fetchJsonOnce<T>(url, false);
  if (first.ok || !(first.status === 0 || RETRY_STATUS.has(first.status))) return first;
  await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
  return fetchJsonOnce<T>(url, true);
}

async function getJson<T>(url: string): Promise<T | null> {
  const result = await fetchJson<T>(url);
  return result.ok ? result.data : null;
}

/**
 * Normalize a list response that may be a bare array or a paginated
 * `{ results: [...] }` / `{ articles: [...] }` envelope.
 */
function toList<T>(data: any): T[] {
  if (Array.isArray(data)) return data as T[];
  if (Array.isArray(data?.results)) return data.results as T[];
  if (Array.isArray(data?.articles)) return data.articles as T[];
  if (Array.isArray(data?.data)) return data.data as T[];
  return [];
}

/** Fetch the full list of published articles (best-effort, never throws). */
export async function getArticles(): Promise<Article[]> {
  const data = await getJson<any>(apiUrl("content/articles/"));
  return toList<Article>(data);
}

function articleFrom(data: unknown): Article | null {
  if (!data || typeof data !== "object") return null;
  // Some backends wrap detail responses in `{ data: {...} }`.
  const article = ((data as { data?: unknown }).data ?? data) as Article | null;
  return article && typeof article === "object" && (article.slug || article.title) ? article : null;
}

/** Fetch a single article by slug (best-effort, returns null when missing). */
export async function getArticle(slug: string): Promise<Article | null> {
  if (!slug) return null;
  return articleFrom(await getJson<unknown>(apiUrl(`content/articles/${encodeURIComponent(slug)}/`)));
}

/** Статью не удалось получить из-за сбоя API — это не «такой статьи нет». */
export class ArticleUnavailableError extends Error {
  constructor(slug: string, status: number) {
    super(`blog article "${slug}" is unavailable: API status ${status || "network error"}`);
    this.name = "ArticleUnavailableError";
  }
}

/**
 * Статья для страницы /blog/[slug]. null — только если API ответил «нет такой» (404);
 * при сбое (лимит, 5xx, обрыв) — исключение, и страница отвечает 500. Раньше любой сбой
 * превращался в 404, а на 404 поисковик выкидывает живую статью из выдачи; 500 он
 * считает временным и заходит позже.
 */
export async function loadArticle(slug: string): Promise<Article | null> {
  if (!slug) return null;
  const result = await fetchJson<unknown>(apiUrl(`content/articles/${encodeURIComponent(slug)}/`));
  if (result.ok) return articleFrom(result.data);
  if (result.status === 404) return null;
  throw new ArticleUnavailableError(slug, result.status);
}

/**
 * Fetch the flagship article for the home page WITH its full body.
 *
 * The list serializer (`getArticles`) omits `content`, so we take the newest
 * published article from the list (it is already ordered newest-first) and then
 * re-fetch its detail by slug to obtain the full markdown body. Returns null
 * when there is no published article or the detail fetch fails.
 */
export async function getHomeArticle(): Promise<Article | null> {
  const list = await getArticles();
  const latest = list.find((a) => a && a.slug);
  if (!latest?.slug) return null;
  return getArticle(latest.slug);
}

/** Fetch dynamic site settings (best-effort, returns null on any failure). */
export async function getSiteSettings(): Promise<SiteSettings | null> {
  const data = await getJson<any>(apiUrl("content/site-settings/"));
  if (!data) return null;
  return (data?.data ?? data) as SiteSettings;
}

/* ---------- small content helpers shared by the blog pages ---------- */

/** Best available cover image URL for an article (absolute or site-relative). */
export function articleCover(a: Article): string {
  // cover_url — «внешний URL обложки» из админки: раньше сайт его не показывал.
  return (a.cover || a.cover_url || a.image || "").toString();
}

/** Best available publish date (ISO string) for an article. */
export function articleDate(a: Article): string {
  return (a.date || a.published_at || a.created_at || "").toString();
}

/** Best available display title (handles per-language API fields title_ru/en/kg). */
export function articleTitle(a: Article): string {
  return (a.title || a.title_ru || a.title_en || a.title_kg || "").toString();
}

/** Best available article body Markdown (handles per-language content_ru/en/kg). */
export function articleBody(a: Article): string {
  return (a.content || a.content_ru || a.content_en || a.content_kg || "").toString();
}

/** Best available SEO title / description with sensible fallbacks. */
export function articleMeta(a: Article): { title: string; description: string } {
  return {
    title: (a.meta_title || articleTitle(a)).toString(),
    description: (a.meta_description || a.excerpt || "").toString(),
  };
}

/* ---------- table of contents (TOC) from Markdown headings ---------- */

/** Slugify heading text into an anchor id (Cyrillic-aware). */
export function slugify(text: string): string {
  return text
    .toString()
    .trim()
    .toLowerCase()
    .replace(/[`*_~>#]/g, "") // strip common markdown marks
    .replace(/\s+/g, "-")
    .replace(/[^\p{L}\p{N}-]+/gu, "") // keep letters/numbers/hyphen (any script)
    .replace(/-{2,}/g, "-")
    .replace(/^-+|-+$/g, "");
}

export type TocItem = { id: string; text: string; level: number };

/**
 * Extract an ordered list of H2/H3 headings from Markdown content for the
 * article TOC. Ignores headings inside fenced code blocks.
 */
export function extractToc(markdown: string): TocItem[] {
  if (!markdown) return [];
  const lines = markdown.split(/\r?\n/);
  const items: TocItem[] = [];
  const seen = new Map<string, number>();
  let inFence = false;
  for (const line of lines) {
    if (/^\s*(```|~~~)/.test(line)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const m = /^(#{2,3})\s+(.+?)\s*#*\s*$/.exec(line);
    if (!m) continue;
    const level = m[1].length;
    const text = m[2].replace(/[*_`~]/g, "").trim();
    if (!text) continue;
    let id = slugify(text) || "section";
    const n = seen.get(id) || 0;
    seen.set(id, n + 1);
    if (n > 0) id = `${id}-${n}`;
    items.push({ id, text, level });
  }
  return items;
}

/** Пакет кредитов с витрины (`/api/plans/packages/`). */
export type PublicPackage = { name: string; price: number; tokens: number; bonus_tokens?: number };

/**
 * Активные пакеты — для SEO-описания и разметки цен на /pricing. Раньше цены там
 * были вписаны руками и продолжали обещать поисковикам пакет за 190 сом,
 * когда его уже сняли с продажи.
 */
export async function getPackages(): Promise<PublicPackage[]> {
  const data = await getJson<any>(apiUrl("plans/packages/"));
  return toList<any>(data)
    .map((p) => ({
      name: String(p?.name || "").trim(),
      price: Number(p?.price),
      tokens: Number(p?.tokens) || 0,
      bonus_tokens: Number(p?.bonus_tokens) || 0,
    }))
    .filter((p) => p.name && Number.isFinite(p.price) && p.price > 0);
}
