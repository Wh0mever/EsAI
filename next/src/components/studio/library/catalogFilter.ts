/**
 * Каталог сцен по ТЗ «300 сцен» (Fara, 08.12.2026): подборки, форматы и темы
 * с подтемами, поиск. Чистые функции — их делят состояние студии и панель
 * фильтров; тесты рядом (catalogFilter.test.mjs).
 *
 * Правила из ТЗ:
 *  - между направлениями «И»: формат И тема;
 *  - внутри направления «ИЛИ»: Скетчи ИЛИ Мемы;
 *  - подтемы сужают свою категорию («Скетчи · 2 персонажа»), без подтем — вся категория;
 *  - поиск по названию, подписи и описанию работает вместе с фильтрами;
 *  - «Все сцены» сбрасывает всё; сцена в выдаче — один раз, сколько бы рубрик ни совпало.
 */
import type { Preset } from "../cartoonTypes";

export type TaxSub = { slug: string; title: string };
export type TaxCat = { slug: string; title: string; emoji: string; subs: TaxSub[] };
/** Дерево рубрик витрины: сервер отдаёт только рубрики, где есть показанные сцены. */
export type Taxonomy = { formats: TaxCat[]; themes: TaxCat[] };
export type Direction = "formats" | "themes";
export const DIRECTIONS: readonly Direction[] = ["formats", "themes"];
export type Collection = "all" | "popular" | "pick";
/** Выбор в направлении: категории в порядке выбора; subs пусто — вся категория. */
export type DirPick = readonly { cat: string; subs: readonly string[] }[];
export type CatalogFilter = {
  collection: Collection;
  formats: DirPick;
  themes: DirPick;
  q: string;
};

export const NO_FILTER: CatalogFilter = { collection: "all", formats: [], themes: [], q: "" };
export const EMPTY_TAXONOMY: Taxonomy = { formats: [], themes: [] };
/** Поиск короче — не ищем: «к» нашло бы половину библиотеки. */
const MIN_QUERY = 2;
export const QUERY_MAX = 80;

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): string => (typeof v === "string" ? v.trim() : "");

function parseCats(raw: unknown): TaxCat[] {
  if (!Array.isArray(raw)) return [];
  const out: TaxCat[] = [];
  for (const c of raw) {
    if (!isObj(c) || !str(c.slug) || !str(c.title)) continue;
    const subs = (Array.isArray(c.subs) ? c.subs : [])
      .filter((s): s is Record<string, unknown> => isObj(s) && Boolean(str(s.slug)) && Boolean(str(s.title)))
      .map((s) => ({ slug: str(s.slug), title: str(s.title) }));
    out.push({ slug: str(c.slug), title: str(c.title), emoji: str(c.emoji), subs });
  }
  return out;
}

/** Дерево из ответа сервера; чего-то нет или оно кривое — пустое (витрина покажет прежние разделы). */
export function parseTaxonomy(raw: unknown): Taxonomy {
  if (!isObj(raw)) return EMPTY_TAXONOMY;
  return { formats: parseCats(raw.formats), themes: parseCats(raw.themes) };
}

export const hasTaxonomy = (t: Taxonomy): boolean => t.formats.length + t.themes.length > 0;

export const isFiltered = (f: CatalogFilter): boolean =>
  f.collection !== "all" || f.formats.length > 0 || f.themes.length > 0 || normText(f.q).length >= MIN_QUERY;

/** Для поиска: регистр, «ё», знаки препинания не важны. */
export function normText(s: string): string {
  return s
    .toLowerCase()
    .replace(/ё/g, "е")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

/** Все слова запроса есть в названии, подписи или описании (в любом порядке). */
export function matchesQuery(p: Preset, q: string): boolean {
  const query = normText(q);
  if (query.length < MIN_QUERY) return true;
  const hay = normText(`${p.title} ${p.subtitle} ${p.description ?? ""}`);
  return query.split(" ").every((word) => hay.includes(word));
}

export function matchesPick(tags: ReadonlySet<string>, pick: DirPick): boolean {
  if (pick.length === 0) return true;
  return pick.some(({ cat, subs }) => (subs.length ? subs.some((s) => tags.has(s)) : tags.has(cat)));
}

function collectionOf(presets: readonly Preset[], collection: Collection, popular: readonly string[]): Preset[] {
  if (collection === "pick") return presets.filter((p) => p.is_pick);
  if (collection === "popular") {
    // Порядок «Популярного» — серверный (по успешным запускам).
    const bySlug = new Map(presets.map((p) => [p.slug, p]));
    const seen = new Set<string>();
    const out: Preset[] = [];
    for (const slug of popular) {
      const p = bySlug.get(slug);
      if (p && !seen.has(slug)) {
        seen.add(slug);
        out.push(p);
      }
    }
    return out;
  }
  return [...presets];
}

/** Выдача витрины. skip — направление, которое не учитываем (для подсчёта его чипов). */
export function filterPresets(
  presets: readonly Preset[],
  f: CatalogFilter,
  popular: readonly string[],
  skip?: Direction,
): Preset[] {
  return collectionOf(presets, f.collection, popular).filter((p) => {
    const tags = new Set(p.tags ?? []);
    return DIRECTIONS.every((d) => d === skip || matchesPick(tags, f[d])) && matchesQuery(p, f.q);
  });
}

/**
 * Сколько сцен даст каждая рубрика направления при остальных фильтрах. Чип,
 * который привёл бы в пустоту, прячем (кроме уже выбранных — их надо уметь снять).
 */
export function facetCounts(
  presets: readonly Preset[],
  f: CatalogFilter,
  popular: readonly string[],
  dir: Direction,
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const p of filterPresets(presets, f, popular, dir)) {
    for (const tag of new Set(p.tags ?? [])) out[tag] = (out[tag] ?? 0) + 1;
  }
  return out;
}

export function setCollection(f: CatalogFilter, c: Collection): CatalogFilter {
  // «Все сцены» — сброс всего; повторное нажатие на подборку её снимает.
  if (c === "all") return NO_FILTER;
  return { ...f, collection: f.collection === c ? "all" : c };
}

export function toggleCat(f: CatalogFilter, dir: Direction, cat: string): CatalogFilter {
  const pick = f[dir];
  const next = pick.some((x) => x.cat === cat) ? pick.filter((x) => x.cat !== cat) : [...pick, { cat, subs: [] }];
  return { ...f, [dir]: next };
}

export function toggleSub(f: CatalogFilter, dir: Direction, cat: string, sub: string): CatalogFilter {
  const pick = f[dir];
  const entry = pick.find((x) => x.cat === cat);
  if (!entry) return { ...f, [dir]: [...pick, { cat, subs: [sub] }] };
  const subs = entry.subs.includes(sub) ? entry.subs.filter((s) => s !== sub) : [...entry.subs, sub];
  return { ...f, [dir]: pick.map((x) => (x.cat === cat ? { cat, subs } : x)) };
}

export const setQuery = (f: CatalogFilter, q: string): CatalogFilter => ({ ...f, q: q.slice(0, QUERY_MAX) });

/** Чип активного фильтра под панелью: что выбрано и как это снять. */
export type ActiveChip =
  | { kind: "collection"; key: string; collection: Exclude<Collection, "all"> }
  | { kind: "cat"; key: string; dir: Direction; cat: string; label: string; emoji: string }
  | { kind: "sub"; key: string; dir: Direction; cat: string; sub: string; label: string; emoji: string }
  | { kind: "q"; key: string; label: string };

export function activeChips(f: CatalogFilter, tax: Taxonomy): ActiveChip[] {
  const out: ActiveChip[] = [];
  if (f.collection !== "all") out.push({ kind: "collection", key: `c:${f.collection}`, collection: f.collection });
  for (const dir of DIRECTIONS) {
    for (const { cat, subs } of f[dir]) {
      const node = tax[dir].find((c) => c.slug === cat);
      const title = node?.title ?? cat;
      const emoji = node?.emoji ?? "";
      if (!subs.length) {
        out.push({ kind: "cat", key: `${dir}:${cat}`, dir, cat, label: title, emoji });
        continue;
      }
      for (const sub of subs) {
        const subTitle = node?.subs.find((s) => s.slug === sub)?.title ?? sub;
        out.push({ kind: "sub", key: `${dir}:${cat}:${sub}`, dir, cat, sub, label: `${title} · ${subTitle}`, emoji });
      }
    }
  }
  const q = f.q.trim();
  if (normText(q).length >= MIN_QUERY) out.push({ kind: "q", key: "q", label: q });
  return out;
}

/** Снять один фильтр крестиком. Последняя подтема уходит вместе со своей категорией. */
export function removeChip(f: CatalogFilter, chip: ActiveChip): CatalogFilter {
  switch (chip.kind) {
    case "collection":
      return { ...f, collection: "all" };
    case "q":
      return { ...f, q: "" };
    case "cat":
      return { ...f, [chip.dir]: f[chip.dir].filter((x) => x.cat !== chip.cat) };
    case "sub": {
      const entry = f[chip.dir].find((x) => x.cat === chip.cat);
      if (!entry || entry.subs.length <= 1) return { ...f, [chip.dir]: f[chip.dir].filter((x) => x.cat !== chip.cat) };
      return toggleSub(f, chip.dir, chip.cat, chip.sub);
    }
  }
}

/** Убрать из выбора рубрики, которых больше нет в дереве (сменился язык, рубрику скрыли). */
export function pruneFilter(f: CatalogFilter, tax: Taxonomy): CatalogFilter {
  let changed = false;
  const prune = (dir: Direction): DirPick => {
    const cats = new Map(tax[dir].map((c) => [c.slug, new Set(c.subs.map((s) => s.slug))]));
    const out = [];
    for (const { cat, subs } of f[dir]) {
      const known = cats.get(cat);
      if (!known) {
        changed = true;
        continue;
      }
      const kept = subs.filter((s) => known.has(s));
      if (kept.length !== subs.length) changed = true;
      out.push({ cat, subs: kept });
    }
    return out;
  };
  const next = { ...f, formats: prune("formats"), themes: prune("themes") };
  return changed ? next : f;
}
