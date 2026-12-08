/**
 * Каталог сцен в панели по ТЗ «300 сцен» (Fara, 08.12.2026): рубрики, массовые
 * действия, импорт и выгрузка, похожие названия. Контракт — core/cartoon/catalog.py
 * и рубрики в core/cartoon/panel.py (tags_rows, clean_tag, …); пути и разбор сцен —
 * в scenesAdmin.ts.
 *
 * Рубрики: форматы и темы — два независимых направления, у каждого категории с
 * одним уровнем подтем; сцена стоит в любом числе рубрик, подтема тянет свою
 * категорию. Сценарный приём — плоский список, у сцены один, на сайте не виден.
 *
 * Модуль чистый (без React и сети) — его проверяет catalogAdmin.test.mjs.
 */

import {
  CHECK_PATH,
  EXPORT_PATH,
  chars,
  collapse,
  emojiOf,
  int,
  isRow,
  parseScene,
  rows,
  sortError,
  text,
  typedSort,
  type Filters,
  type Limits,
  type Scene,
  type SceneSort,
  type Tag,
  type TagKind,
} from "./scenesAdmin";

/* ------------------------------------------------------------------ */
/* Дерево рубрик                                                       */
/* ------------------------------------------------------------------ */

export type TagNode = { tag: Tag; subs: Tag[] };

export type TagIndex = {
  byId: ReadonlyMap<number, Tag>;
  /** Категории направления по порядку, у каждой — её подтемы по порядку. */
  tree: Readonly<Record<TagKind, readonly TagNode[]>>;
  /** Категория → номера её подтем. */
  family: ReadonlyMap<number, readonly number[]>;
  /** Подтема → номер её категории. */
  parents: ReadonlyMap<number, number>;
};

export const KIND_LABEL: Record<TagKind, string> = {
  format: "Форматы",
  theme: "Темы",
  technique: "Сценарные приёмы",
};

const byOrder = (a: Tag, b: Tag): number => a.sort - b.sort || a.id - b.id;

/**
 * Рубрики деревом. Подтема, чьей категории нет в списке (или категория чужого
 * направления, или сама подтема), встаёт как категория: потерять её из вида
 * хуже, чем показать не на месте.
 */
export function indexTags(tags: readonly Tag[]): TagIndex {
  const byId = new Map(tags.map((t) => [t.id, t]));
  const parents = new Map<number, number>();
  const kids = new Map<number, Tag[]>();
  for (const tag of tags) {
    const parent = tag.parentId !== null ? byId.get(tag.parentId) : undefined;
    if (!parent || parent.kind !== tag.kind || parent.parentId !== null) continue;
    parents.set(tag.id, parent.id);
    kids.set(parent.id, [...(kids.get(parent.id) ?? []), tag]);
  }
  const tree: Record<TagKind, TagNode[]> = { format: [], theme: [], technique: [] };
  for (const tag of [...tags].sort(byOrder)) {
    if (parents.has(tag.id)) continue;
    tree[tag.kind].push({ tag, subs: (kids.get(tag.id) ?? []).sort(byOrder) });
  }
  const family = new Map([...kids].map(([id, list]) => [id, list.map((t) => t.id)]));
  return { byId, tree, family, parents };
}

/** «🎭 Скетчи» — рубрика со значком. */
export const tagName = (tag: Pick<Tag, "emoji" | "title" | "slug">): string =>
  [tag.emoji, tag.title].filter(Boolean).join(" ") || tag.slug;

/** «Скетчи / 2 персонажа» — подтема вместе с категорией, как в выгрузке (catalog._tag_name). */
export function tagFullName(tag: Tag, index: Pick<TagIndex, "byId" | "parents">): string {
  const parentId = index.parents.get(tag.id);
  const parent = parentId !== undefined ? index.byId.get(parentId) : undefined;
  const own = tag.title || tag.slug;
  return parent ? `${parent.title || parent.slug} / ${own}` : own;
}

const fold = (s: string): string => s.toLocaleLowerCase("ru").replace(/ё/g, "е");
const tagHit = (tag: Tag, q: string): boolean =>
  [tag.title, tag.titleEn, tag.titleKg, tag.slug].some((field) => fold(field).includes(q));

/** Поиск по дереву: совпала категория — с ней все её подтемы; совпали подтемы — категория с ними одними. */
export function searchTree(nodes: readonly TagNode[], query: string): TagNode[] {
  const q = fold(collapse(query));
  if (!q) return [...nodes];
  const out: TagNode[] = [];
  for (const node of nodes) {
    if (tagHit(node.tag, q)) {
      out.push(node);
      continue;
    }
    const subs = node.subs.filter((sub) => tagHit(sub, q));
    if (subs.length) out.push({ tag: node.tag, subs });
  }
  return out;
}

/**
 * Отметить или снять рубрику. linked (форма сцены, «Добавить рубрики»):
 * подтема ставит и свою категорию — так сохранит сервер (clean_tag_ids), а
 * снятая категория снимает свои подтемы — иначе сервер вернул бы её следом за
 * ними. Без linked (выбор для «Убрать рубрики») — просто отметки.
 */
export function toggleTag(
  selected: readonly number[],
  id: number,
  on: boolean,
  index: Pick<TagIndex, "family" | "parents">,
  linked = true,
): number[] {
  const next = new Set(selected);
  if (on) {
    next.add(id);
    const parent = linked ? index.parents.get(id) : undefined;
    if (parent !== undefined) next.add(parent);
  } else {
    next.delete(id);
    if (linked) for (const sub of index.family.get(id) ?? []) next.delete(sub);
  }
  return [...next].sort((a, b) => a - b);
}

/** Подтемы — вместе с их категориями: так рубрики сцены сохранит сервер. */
export function withParents(ids: readonly number[], index: Pick<TagIndex, "parents">): number[] {
  const next = new Set(ids);
  for (const id of ids) {
    const parent = index.parents.get(id);
    if (parent !== undefined) next.add(parent);
  }
  return [...next].sort((a, b) => a - b);
}

export type TagCount = { total: number; published: number };

/**
 * Сцен у рубрики — как считает сервер (panel.tags_rows): без архива;
 * опубликованные — с роликом превью (у приёма — просто опубликованные).
 * Считаем по своему списку: числа сервера устарели бы после первой правки
 * сцены. withArchive — для выбранных сцен массового действия: там считаются все.
 */
export function tagCounts(scenes: readonly Scene[], withArchive = false): Map<number, TagCount> {
  const out = new Map<number, TagCount>();
  const bump = (id: number, published: boolean) => {
    const count = out.get(id) ?? { total: 0, published: 0 };
    count.total += 1;
    if (published) count.published += 1;
    out.set(id, count);
  };
  for (const scene of scenes) {
    if (scene.stage === "archived" && !withArchive) continue;
    for (const id of new Set(scene.tagIds)) bump(id, scene.published && scene.preview.video !== null);
    if (scene.techniqueId !== null) bump(scene.techniqueId, scene.published);
  }
  return out;
}

export type SceneTagGroup = { category: Tag; subs: Tag[] };

/** Рубрики сцены одного направления — для строки: категория и отмеченные у неё подтемы. */
export function sceneTagGroups(tagIds: readonly number[], index: TagIndex, kind: TagKind): SceneTagGroup[] {
  const mine = new Set(tagIds);
  const out: SceneTagGroup[] = [];
  for (const node of index.tree[kind]) {
    const subs = node.subs.filter((sub) => mine.has(sub.id));
    if (mine.has(node.tag.id) || subs.length) out.push({ category: node.tag, subs });
  }
  return out;
}

export type TagOption = { id: number; label: string };

/** Рубрики направления для выпадающего списка: категория, под ней подтемы с отступом; скрытые помечены. */
export function tagOptions(index: TagIndex, kind: TagKind, counts?: ReadonlyMap<number, TagCount>): TagOption[] {
  const label = (tag: Tag, sub: boolean): string => {
    const name = sub ? `   · ${tag.title || tag.slug}` : tagName(tag);
    const count = counts ? ` (${counts.get(tag.id)?.total ?? 0})` : "";
    return `${name}${count}${tag.visible ? "" : " — скрыта"}`;
  };
  const out: TagOption[] = [];
  for (const node of index.tree[kind]) {
    out.push({ id: node.tag.id, label: label(node.tag, false) });
    for (const sub of node.subs) out.push({ id: sub.id, label: label(sub, true) });
  }
  return out;
}

/** Дерево только из рубрик, что есть у этих сцен (counts — их tagCounts): убрать можно только их. */
export function presentTree(nodes: readonly TagNode[], counts: ReadonlyMap<number, TagCount>): TagNode[] {
  const has = (id: number) => (counts.get(id)?.total ?? 0) > 0;
  const out: TagNode[] = [];
  for (const node of nodes) {
    const subs = node.subs.filter((sub) => has(sub.id));
    if (has(node.tag.id) || subs.length) out.push({ tag: node.tag, subs });
  }
  return out;
}

/** «1 категория», «3 категории», «11 категорий». */
export function plural(n: number, forms: readonly [string, string, string]): string {
  const tens = Math.abs(n) % 100;
  const ones = tens % 10;
  const form = tens >= 11 && tens <= 14 ? forms[2] : ones === 1 ? forms[0] : ones >= 2 && ones <= 4 ? forms[1] : forms[2];
  return `${n} ${form}`;
}

/** «11 категорий, 102 подтемы» — сколько рубрик в направлении. */
export function treeSummary(index: Pick<TagIndex, "tree">, kind: TagKind): string {
  const nodes = index.tree[kind];
  if (kind === "technique") return plural(nodes.length, ["приём", "приёма", "приёмов"]);
  const subs = nodes.reduce((sum, node) => sum + node.subs.length, 0);
  return `${plural(nodes.length, ["категория", "категории", "категорий"])}, ${plural(subs, ["подтема", "подтемы", "подтем"])}`;
}

/** Рубрика или её категория скрыта — на сайте её нет. */
export function tagHidden(tag: Tag, index: Pick<TagIndex, "byId" | "parents">): boolean {
  if (!tag.visible) return true;
  const parentId = index.parents.get(tag.id);
  return parentId !== undefined && index.byId.get(parentId)?.visible === false;
}

export const replaceTag = (tags: readonly Tag[], saved: Tag): Tag[] =>
  tags.some((t) => t.id === saved.id) ? tags.map((t) => (t.id === saved.id ? saved : t)) : [...tags, saved];

/* ------------------------------------------------------------------ */
/* Форма рубрики                                                       */
/* ------------------------------------------------------------------ */

export type TagForm = {
  title: string;
  titleEn: string;
  titleKg: string;
  emoji: string;
  /** Как набрано; пусто у новой рубрики — сервер поставит её в конец. */
  sort: string;
  visible: boolean;
  /** null — категория (или приём). */
  parentId: number | null;
};

export const newTagForm = (parentId: number | null = null): TagForm => ({
  title: "",
  titleEn: "",
  titleKg: "",
  emoji: "",
  sort: "",
  visible: true,
  parentId,
});

export const formFromTag = (tag: Tag): TagForm => ({
  title: tag.title,
  titleEn: tag.titleEn,
  titleKg: tag.titleKg,
  emoji: tag.emoji,
  sort: String(tag.sort),
  visible: tag.visible,
  parentId: tag.parentId,
});

/** Что мешает сохранить рубрику; null — можно. Тексты — как у сервера (panel.clean_tag). */
export function validateTag(form: TagForm, limits: Limits, creating: boolean): string | null {
  if (!collapse(form.title)) return "Название рубрики обязательно";
  const texts: [string, string][] = [
    [form.title, "Название рубрики"],
    [form.titleEn, "Название рубрики (EN)"],
    [form.titleKg, "Название рубрики (KG)"],
  ];
  for (const [value, label] of texts) {
    if (chars(collapse(value)) > limits.tagTitleMax) return `${label} длиннее ${limits.tagTitleMax} символов`;
  }
  if (chars(emojiOf(form.emoji)) > limits.emojiMax) return `Значок длиннее ${limits.emojiMax} символов`;
  if ((!creating || form.sort.trim()) && typedSort(form.sort, limits) === null) return sortError(limits);
  return null;
}

export function tagCreateBody(kind: TagKind, form: TagForm, limits: Limits): Record<string, unknown> {
  const body: Record<string, unknown> = {
    kind,
    title: collapse(form.title),
    title_en: collapse(form.titleEn),
    title_kg: collapse(form.titleKg),
    emoji: emojiOf(form.emoji),
    is_active: form.visible,
  };
  if (kind !== "technique" && form.parentId !== null) body.parent_id = form.parentId;
  const sort = typedSort(form.sort, limits);
  if (sort !== null) body.sort_order = sort;
  return body;
}

/** Тело PATCH: только поменявшееся. Пусто — сохранять нечего. */
export function tagChanges(tag: Tag, form: TagForm, limits: Limits): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  const put = (key: string, before: unknown, after: unknown) => {
    if (before !== after) body[key] = after;
  };
  put("title", tag.title, collapse(form.title));
  put("title_en", tag.titleEn, collapse(form.titleEn));
  put("title_kg", tag.titleKg, collapse(form.titleKg));
  put("emoji", tag.emoji, emojiOf(form.emoji));
  put("is_active", tag.visible, form.visible);
  const sort = typedSort(form.sort, limits);
  if (sort !== null) put("sort_order", tag.sort, sort);
  if (tag.kind !== "technique") put("parent_id", tag.parentId, form.parentId);
  return body;
}

/**
 * Куда можно поставить рубрику — те же правила, что у сервера (clean_tag):
 * только в категорию того же направления, один уровень; у приёмов подтем нет;
 * категорию с подтемами подтемой не сделать. locked — почему выбора нет.
 */
export function parentChoices(
  index: TagIndex,
  kind: TagKind,
  self: Tag | null,
): { locked: string | null; options: Tag[] } {
  if (kind === "technique") return { locked: "У сценарных приёмов нет подтем", options: [] };
  if (self && (index.family.get(self.id)?.length ?? 0) > 0) {
    return { locked: "У категории есть подтемы — подтемой её не сделать", options: [] };
  }
  return { locked: null, options: index.tree[kind].map((node) => node.tag).filter((tag) => tag.id !== self?.id) };
}

/* ------------------------------------------------------------------ */
/* Выбор сцен                                                          */
/* ------------------------------------------------------------------ */

/** Отметить или снять несколько сцен сразу. */
export function toggleIds(selected: ReadonlySet<number>, ids: readonly number[], on: boolean): Set<number> {
  const next = new Set(selected);
  for (const id of ids) {
    if (on) next.add(id);
    else next.delete(id);
  }
  return next;
}

export type Selection = { ids: number[]; state: "none" | "some" | "all" };

/**
 * Выбранные среди показанных — только к ним и применяется действие: сцену,
 * которую фильтр спрятал, случайно не задеть.
 */
export function selectionOf(selected: ReadonlySet<number>, shown: readonly { id: number }[]): Selection {
  const ids = shown.filter((s) => selected.has(s.id)).map((s) => s.id);
  return { ids, state: ids.length === 0 ? "none" : ids.length === shown.length ? "all" : "some" };
}

/** После смены фильтров отметка остаётся только у видимых сцен. */
export const keepShown = (selected: ReadonlySet<number>, shown: readonly { id: number }[]): Set<number> =>
  new Set(shown.filter((s) => selected.has(s.id)).map((s) => s.id));

/* ------------------------------------------------------------------ */
/* Массовые действия                                                   */
/* ------------------------------------------------------------------ */

/** Сцен за один запрос (catalog.BULK_MAX). */
export const BULK_MAX = 500;

export type BulkNeed = "tags" | "technique" | null;

/** Что ещё спросить у владельца для действия. */
export const bulkNeed = (action: string): BulkNeed =>
  action === "add_tags" || action === "remove_tags" ? "tags" : action === "set_technique" ? "technique" : null;

/** Что именно сделает сервер (catalog.bulk_scenes) — пояснение в окне действия. */
export function bulkHint(action: string): string {
  switch (action) {
    case "add_tags":
      return "Отмеченные рубрики добавятся к рубрикам сцен; подтема добавит и свою категорию.";
    case "remove_tags":
      return "Отмеченные рубрики уйдут из сцен. Снятая категория уберёт и все свои подтемы; снятая подтема категорию оставит.";
    case "set_technique":
      return "Приём заменит прежний у всех выбранных сцен. «Без приёма» — убрать приём.";
    case "pick":
      return "Сцены встанут в подборку «Выбор EsAI» наверху библиотеки.";
    case "unpick":
      return "Сцены уйдут из подборки «Выбор EsAI».";
    case "publish":
      return "Опубликуются только готовые сцены — с промптом, превью и отметкой теста. Остальные будут пропущены с причиной.";
    case "unpublish":
      return "Сцены пропадут из библиотеки; готовые мультфильмы с ними останутся целы.";
    case "archive":
      return "Сцены уйдут в архив: пропадут из библиотеки, а статистика и готовые мультфильмы сохранятся. Вернуть можно в любой момент.";
    case "restore":
      return "Сцены вернутся из архива неопубликованными — опубликовать их можно отдельно.";
    case "tested":
      return "Отметка «Тестовая генерация проверена» — без неё сцену не опубликовать.";
    case "untested":
      return "У опубликованных сцен отметку не снять — они будут пропущены: сначала снимите их с публикации.";
    default:
      return "";
  }
}

/** Тело запроса или текст: что мешает его отправить. */
export function bulkBody(
  action: string,
  ids: readonly number[],
  extra: { tagIds?: readonly number[]; techniqueId?: number | null } = {},
  tagsMax = 40,
): { body: Record<string, unknown> } | { error: string } {
  const list = [...new Set(ids)];
  if (!list.length) return { error: "Выберите хотя бы одну сцену" };
  if (list.length > BULK_MAX) return { error: `Не больше ${BULK_MAX} сцен за раз — сузьте выбор фильтрами` };
  const body: Record<string, unknown> = { ids: list, action };
  const need = bulkNeed(action);
  if (need === "tags") {
    const tags = [...new Set(extra.tagIds ?? [])].sort((a, b) => a - b);
    if (!tags.length) return { error: "Отметьте хотя бы одну рубрику" };
    if (tags.length > tagsMax) return { error: `Не больше ${tagsMax} рубрик за раз` };
    body.tag_ids = tags;
  } else if (need === "technique") {
    body.technique_id = extra.techniqueId ?? null;
  }
  return { body };
}

export type BulkSkip = { id: number; title: string; reason: string };
export type BulkResult = { action: string; updated: number; unchanged: number; skipped: BulkSkip[]; results: Scene[] };

/** Итог массового действия; null — ответил не сервер панели. */
export function parseBulkResult(payload: unknown): BulkResult | null {
  if (!isRow(payload)) return null;
  const updated = int(payload.updated);
  const unchanged = int(payload.unchanged);
  if (updated === null || unchanged === null) return null;
  return {
    action: text(payload.action),
    updated: Math.max(updated, 0),
    unchanged: Math.max(unchanged, 0),
    skipped: rows(payload.skipped).map((row) => ({
      id: int(row.id) ?? 0,
      title: text(row.title),
      reason: text(row.reason) || "Причина не названа",
    })),
    results: rows(payload.results)
      .map(parseScene)
      .filter((s): s is Scene => s !== null),
  };
}

export const bulkSummary = (r: Pick<BulkResult, "updated" | "unchanged" | "skipped">): string =>
  `Обновлено: ${r.updated} · без изменений: ${r.unchanged} · пропущено: ${r.skipped.length}`;

/* ------------------------------------------------------------------ */
/* Импорт                                                              */
/* ------------------------------------------------------------------ */

/** Потолок файла — как у сервера (catalog.IMPORT_MAX_BYTES). */
export const IMPORT_MAX_BYTES = 2 * 1024 * 1024;

/** Файл, который не стоит и отправлять; null — можно проверять. */
export function importFileError(file: { name: string; size: number }): string | null {
  const name = file.name.toLowerCase();
  if (!name.endsWith(".csv") && !name.endsWith(".json")) return "Нужен файл CSV или JSON — такой, как из «Выгрузить»";
  if (file.size <= 0) return "Файл пустой — выберите его ещё раз";
  if (file.size > IMPORT_MAX_BYTES) return "Файл больше 2 МБ — разбейте его на части";
  return null;
}

export type ImportError = { row: number; slug: string; error: string };
export type ImportChange = { field: string; before: unknown; after: unknown };
export type ImportPreview = {
  row: number;
  slug: string;
  action: "create" | "update";
  title: string;
  changes: ImportChange[];
};
export type ImportReport = {
  dryRun: boolean;
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  errors: ImportError[];
  preview: ImportPreview[];
};

const count = (v: unknown): number => Math.max(int(v) ?? 0, 0);

/** Отчёт импорта (catalog.import_scenes); null — ответил не сервер панели. */
export function parseImportReport(payload: unknown): ImportReport | null {
  if (!isRow(payload) || int(payload.rows) === null) return null;
  return {
    dryRun: payload.dry_run === true,
    rows: count(payload.rows),
    created: count(payload.created),
    updated: count(payload.updated),
    unchanged: count(payload.unchanged),
    errors: rows(payload.errors).map((row) => ({
      row: count(row.row),
      slug: text(row.slug),
      error: text(row.error) || "Строка не прочиталась",
    })),
    preview: rows(payload.preview).map((row) => ({
      row: count(row.row),
      slug: text(row.slug),
      action: row.action === "create" ? "create" : "update",
      title: text(row.title),
      changes: isRow(row.changes)
        ? Object.entries(row.changes).flatMap(([field, pair]) =>
            Array.isArray(pair) && pair.length === 2 ? [{ field, before: pair[0], after: pair[1] }] : [],
          )
        : [],
    })),
  };
}

/** Сколько строк запишет «Применить». */
export const importApplicable = (r: Pick<ImportReport, "created" | "updated">): number => r.created + r.updated;

export function importSummary(r: ImportReport): string {
  const parts = [
    `Строк: ${r.rows}`,
    `новых: ${r.created}`,
    `${r.dryRun ? "изменится" : "изменено"}: ${r.updated}`,
    `без изменений: ${r.unchanged}`,
  ];
  if (r.errors.length) parts.push(`с ошибками: ${r.errors.length}`);
  return parts.join(" · ");
}

/** Подписи полей из отчёта импорта (catalog._COMPARE). */
export const IMPORT_FIELDS: Record<string, string> = {
  title: "Название",
  title_en: "Название (EN)",
  title_kg: "Название (KG)",
  subtitle: "Подпись",
  subtitle_en: "Подпись (EN)",
  subtitle_kg: "Подпись (KG)",
  description: "Описание",
  cast: "Персонажи",
  admin_note: "Заметка",
  scene_prompt: "Промпт сцены",
  motion_prompt: "Промпт движения",
  is_pick: "«Выбор EsAI»",
  audience: "Для кого",
  sort_order: "Порядок",
  technique_id: "Сценарный приём",
  tag_ids: "Рубрики",
};

const SHORT = 140;
const short = (s: string): string => (chars(s) > SHORT ? `${Array.from(s).slice(0, SHORT).join("")}…` : s);

function plainValue(field: string, value: unknown, index: TagIndex, audiences: readonly { key: string; label: string }[]) {
  if (value === null || value === undefined || value === "") return "пусто";
  if (typeof value === "boolean") return value ? "да" : "нет";
  if (field === "technique_id" && typeof value === "number") return index.byId.get(value)?.title || `№${value}`;
  if (field === "audience" && typeof value === "string") return audiences.find((a) => a.key === value)?.label ?? value;
  return typeof value === "string" ? `«${short(value)}»` : short(String(value));
}

/**
 * Изменение поля словами: рубрики — что добавится и что уйдёт (названиями),
 * приём и аудитория — названиями, флаги — да/нет, длинный текст — обрезан.
 */
export function changeText(
  change: ImportChange,
  index: TagIndex,
  audiences: readonly { key: string; label: string }[] = [],
): string {
  if (change.field === "tag_ids") {
    const before = new Set(Array.isArray(change.before) ? change.before.filter((v) => typeof v === "number") : []);
    const after = new Set(Array.isArray(change.after) ? change.after.filter((v) => typeof v === "number") : []);
    const name = (id: number) => {
      const tag = index.byId.get(id);
      return tag ? tagFullName(tag, index) : `№${id}`;
    };
    const added = [...after].filter((id) => !before.has(id)).map((id) => `+ ${name(id)}`);
    const removed = [...before].filter((id) => !after.has(id)).map((id) => `− ${name(id)}`);
    return [...added, ...removed].join(", ") || "без изменений";
  }
  return `${plainValue(change.field, change.before, index, audiences)} → ${plainValue(change.field, change.after, index, audiences)}`;
}

/* ------------------------------------------------------------------ */
/* Выгрузка                                                            */
/* ------------------------------------------------------------------ */

export type ExportFormat = "csv" | "json";

/** Фильтры и порядок списка — параметрами сервера (panel.filter_scenes): выгрузка отдаёт то, что показано. */
export function listParams(filters: Filters, sort: SceneSort): URLSearchParams {
  const p = new URLSearchParams();
  if (filters.stage !== "active") p.set("stage", filters.stage);
  if (filters.section !== "all") p.set("section", String(filters.section));
  if (filters.audience !== "all") p.set("audience", filters.audience);
  if (filters.published !== "all") p.set("published", filters.published === "yes" ? "1" : "0");
  if (filters.pick !== "all") p.set("pick", filters.pick === "yes" ? "1" : "0");
  if (filters.tag === "untagged") p.set("untagged", "1");
  else if (filters.tag !== "all") p.set("tag", String(filters.tag));
  if (filters.technique !== "all") p.set("technique", String(filters.technique));
  const q = filters.q.trim().slice(0, 200);
  if (q) p.set("q", q);
  if (sort !== "order") p.set("sort", sort);
  return p;
}

export function exportPath(format: ExportFormat, filters: Filters, sort: SceneSort): string {
  const p = new URLSearchParams([["format", format]]);
  for (const [key, value] of listParams(filters, sort)) p.append(key, value);
  return `${EXPORT_PATH}?${p.toString()}`;
}

const cleanName = (s: string): string => s.replace(/[\\/:*?"<>|]/g, "").trim();

/** Имя файла из Content-Disposition сервера; нет — запасное. */
export function dispositionName(header: string | null | undefined, fallback: string): string {
  const raw = header ?? "";
  const star = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(raw);
  if (star) {
    try {
      const name = cleanName(decodeURIComponent(star[1].trim().replace(/^"|"$/g, "")));
      if (name) return name;
    } catch {
      // битая кодировка — возьмём обычное имя
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(raw);
  return (plain && cleanName(plain[1])) || fallback;
}

export type ExportFile = { name: string; type: string; text: string };

const BOM = "﻿";

/**
 * Файл выгрузки из ответа сервера. fetch отдаёт CSV текстом уже без BOM — а без
 * него Excel читает UTF-8 как cp1251, поэтому возвращаем его на место. JSON
 * приходит разобранным — собираем обратно с тем же отступом, что у сервера.
 * null — ответ не похож на выгрузку.
 */
export function exportFile(format: ExportFormat, data: unknown, disposition?: string | null): ExportFile | null {
  const name = dispositionName(disposition, `esai-scenes.${format}`);
  if (format === "csv") {
    if (typeof data !== "string") return null;
    return { name, type: "text/csv;charset=utf-8", text: data.startsWith(BOM) ? data : BOM + data };
  }
  if (!Array.isArray(data)) return null;
  return { name, type: "application/json;charset=utf-8", text: JSON.stringify(data, null, 1) };
}

/* ------------------------------------------------------------------ */
/* Похожие названия и код                                              */
/* ------------------------------------------------------------------ */

export type SimilarScene = { id: number; title: string; slug: string; archived: boolean; same: boolean };
export type SceneCheck = { similar: SimilarScene[]; slug: { ok: boolean; error: string } | null };

/**
 * О чём спросить сервер; пусто — спрашивать нечего. Название короче 3 букв
 * сервер не сравнивает (catalog.similar_titles), код — только у новой сцены.
 */
export function checkQuery(input: { title: string; slug: string; exclude: number | null }): string {
  const p = new URLSearchParams();
  const title = collapse(input.title);
  if (chars(title) >= 3) p.set("title", title);
  const slug = input.slug.trim();
  if (slug) p.set("slug", slug);
  if (!p.toString()) return "";
  if (input.exclude !== null) p.set("exclude", String(input.exclude));
  return p.toString();
}

export const checkPath = (query: string): string => `${CHECK_PATH}?${query}`;

/** Ответ проверки; null — ответил не сервер панели. */
export function parseCheck(payload: unknown): SceneCheck | null {
  if (!isRow(payload)) return null;
  const similar: SimilarScene[] = [];
  for (const row of rows(payload.similar)) {
    const id = int(row.id);
    if (id === null || id <= 0 || similar.some((s) => s.id === id)) continue;
    similar.push({ id, title: text(row.title), slug: text(row.slug), archived: row.archived === true, same: row.same === true });
  }
  const slug = isRow(payload.slug) ? { ok: payload.slug.ok === true, error: text(payload.slug.error) } : null;
  return { similar, slug };
}
