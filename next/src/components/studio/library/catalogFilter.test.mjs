// Мультстудия, каталог сцен (ТЗ «300 сцен»): подборки, форматы/темы с подтемами, поиск.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/components/studio/library/*.test.mjs
import "../../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const {
  NO_FILTER,
  activeChips,
  facetCounts,
  filterPresets,
  hasTaxonomy,
  isFiltered,
  matchesQuery,
  parseTaxonomy,
  pruneFilter,
  removeChip,
  setCollection,
  setQuery,
  toggleCat,
  toggleSub,
} = await import("./catalogFilter.ts");

const scene = (slug, tags, extra = {}) => ({
  id: slug.length,
  slug,
  title: extra.title ?? slug,
  subtitle: extra.subtitle ?? "",
  description: extra.description ?? "",
  preview_video: "",
  preview_poster: "",
  duration: 5,
  aspect_ratio: "16:9",
  credits: 100,
  category: "",
  audience: "adults",
  is_pick: Boolean(extra.pick),
  tags,
});

const LIB = [
  scene("call", ["f-sketches", "f-sketches-2", "t-work", "t-work-office"], { title: "Звонок начальника" }),
  scene("date", ["f-sketches", "f-sketches-2", "t-love", "t-love-date"], { title: "Свидание вслепую", pick: true }),
  scene("meme", ["f-memes", "t-work"], { title: "Понедельник", description: "Герой опаздывает на работу" }),
  scene("roof", ["f-trailers", "t-adventure"], { title: "Крыша", subtitle: "Ёлка на рассвете" }),
  scene("bare", [], { title: "Без рубрик" }),
];
const TAX = parseTaxonomy({
  formats: [
    { slug: "f-sketches", title: "Скетчи", emoji: "🎭", subs: [{ slug: "f-sketches-2", title: "2 персонажа" }] },
    { slug: "f-memes", title: "Мемы", emoji: "😂", subs: [] },
    { slug: "f-trailers", title: "Трейлеры", emoji: "🎬", subs: [] },
  ],
  themes: [
    { slug: "t-work", title: "Работа", emoji: "💼", subs: [{ slug: "t-work-office", title: "Офис" }] },
    { slug: "t-love", title: "Любовь", emoji: "❤️", subs: [{ slug: "t-love-date", title: "Свидание" }] },
    { slug: "t-adventure", title: "Приключения", emoji: "🗺", subs: [] },
  ],
});
const slugs = (list) => list.map((p) => p.slug);
const run = (f, popular = []) => slugs(filterPresets(LIB, f, popular));

test("без фильтров — вся библиотека, каждая сцена один раз", () => {
  assert.deepEqual(run(NO_FILTER), ["call", "date", "meme", "roof", "bare"]);
  assert.equal(isFiltered(NO_FILTER), false);
});

test("внутри направления — ИЛИ, между направлениями — И", () => {
  let f = toggleCat(NO_FILTER, "formats", "f-sketches");
  f = toggleCat(f, "formats", "f-memes");
  assert.deepEqual(run(f), ["call", "date", "meme"]);
  f = toggleCat(f, "themes", "t-work");
  assert.deepEqual(run(f), ["call", "meme"]);
  assert.equal(isFiltered(f), true);
});

test("подтема сужает свою категорию, снятая последняя подтема — снова вся категория", () => {
  let f = toggleCat(NO_FILTER, "themes", "t-love");
  f = toggleCat(f, "themes", "t-work");
  f = toggleSub(f, "themes", "t-work", "t-work-office");
  // Любовь — целиком, Работа — только Офис.
  assert.deepEqual(run(f), ["call", "date"]);
  f = toggleSub(f, "themes", "t-work", "t-work-office");
  assert.deepEqual(run(f), ["call", "date", "meme"]);
});

test("подтема без выбранной категории выбирает и категорию", () => {
  const f = toggleSub(NO_FILTER, "formats", "f-sketches", "f-sketches-2");
  assert.deepEqual(f.formats, [{ cat: "f-sketches", subs: ["f-sketches-2"] }]);
  assert.deepEqual(run(f), ["call", "date"]);
});

test("подборки: Популярное — в серверном порядке, Выбор EsAI, Все сцены сбрасывает всё", () => {
  const popular = setCollection(NO_FILTER, "popular");
  assert.deepEqual(run(popular, ["roof", "call", "gone", "roof"]), ["roof", "call"]);
  // Подборка работает вместе с рубриками.
  assert.deepEqual(run(toggleCat(popular, "formats", "f-sketches"), ["roof", "call"]), ["call"]);
  assert.deepEqual(run(setCollection(NO_FILTER, "pick")), ["date"]);
  assert.equal(setCollection(popular, "popular").collection, "all");
  const busy = setQuery(toggleCat(popular, "themes", "t-work"), "звонок");
  assert.deepEqual(setCollection(busy, "all"), NO_FILTER);
});

test("поиск: название, подпись и описание; регистр и «ё» не важны; вместе с фильтрами", () => {
  assert.equal(matchesQuery(LIB[2], "работу"), true);
  assert.equal(matchesQuery(LIB[3], "елка рассвете"), true);
  assert.equal(matchesQuery(LIB[0], "ЗВОНОК"), true);
  assert.equal(matchesQuery(LIB[0], "звонок свидание"), false);
  assert.equal(matchesQuery(LIB[0], "з"), true); // одна буква — не ищем
  assert.deepEqual(run(setQuery(NO_FILTER, "свидание")), ["date"]);
  assert.deepEqual(run(setQuery(toggleCat(NO_FILTER, "formats", "f-memes"), "свидание")), []);
  assert.equal(setQuery(NO_FILTER, "x".repeat(200)).q.length, 80);
});

test("счётчики чипов учитывают остальные фильтры, но не своё направление", () => {
  const f = toggleCat(toggleCat(NO_FILTER, "formats", "f-memes"), "themes", "t-work");
  const formats = facetCounts(LIB, f, [], "formats");
  assert.equal(formats["f-sketches"], 1); // call: работа
  assert.equal(formats["f-memes"], 1);
  assert.equal(formats["f-trailers"], undefined);
  const themes = facetCounts(LIB, f, [], "themes");
  assert.equal(themes["t-work"], 1);
  assert.equal(themes["t-love"], undefined);
});

test("активные фильтры: подписи, снятие крестиком", () => {
  let f = setCollection(NO_FILTER, "pick");
  f = toggleCat(f, "formats", "f-sketches");
  f = toggleSub(f, "themes", "t-work", "t-work-office");
  f = setQuery(f, " крыша ");
  const chips = activeChips(f, TAX);
  assert.deepEqual(
    chips.map((c) => c.kind === "collection" ? c.collection : c.label),
    ["pick", "Скетчи", "Работа · Офис", "крыша"],
  );
  // Крестик у последней подтемы снимает и категорию — иначе фильтр «не уходил» бы.
  const noOffice = removeChip(f, chips[2]);
  assert.deepEqual(noOffice.themes, []);
  assert.equal(removeChip(f, chips[0]).collection, "all");
  assert.equal(removeChip(f, chips[3]).q, "");
  assert.deepEqual(removeChip(f, chips[1]).formats, []);
});

test("крестик у одной из двух подтем оставляет вторую", () => {
  let f = toggleSub(NO_FILTER, "themes", "t-work", "t-work-office");
  f = toggleSub(f, "themes", "t-work", "t-work-remote");
  const chip = activeChips(f, TAX).find((c) => c.kind === "sub" && c.sub === "t-work-office");
  assert.deepEqual(removeChip(f, chip).themes, [{ cat: "t-work", subs: ["t-work-remote"] }]);
});

test("кривое дерево с сервера — пустое, витрина вернётся к прежним разделам", () => {
  assert.equal(hasTaxonomy(parseTaxonomy(null)), false);
  assert.equal(hasTaxonomy(parseTaxonomy({ formats: "x", themes: [{ slug: "" }] })), false);
  assert.equal(hasTaxonomy(TAX), true);
  assert.deepEqual(parseTaxonomy({ formats: [{ slug: "a", title: "A", subs: [{ slug: "b" }] }] }).formats, [
    { slug: "a", title: "A", emoji: "", subs: [] },
  ]);
});

test("исчезнувшие рубрики выпадают из выбора, прежний объект — если ничего не ушло", () => {
  let f = toggleCat(NO_FILTER, "formats", "f-gone");
  f = toggleSub(f, "themes", "t-work", "t-work-gone");
  const pruned = pruneFilter(f, TAX);
  assert.deepEqual(pruned.formats, []);
  assert.deepEqual(pruned.themes, [{ cat: "t-work", subs: [] }]);
  const fine = toggleCat(NO_FILTER, "formats", "f-memes");
  assert.equal(pruneFilter(fine, TAX), fine);
});
