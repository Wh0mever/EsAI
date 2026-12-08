// Админка, сцены мультстудии по ТЗ «300 сцен»: этапы, рубрики сцены, фильтры,
// порядок, черновик и публикация (scenesAdmin.ts). Рубрики, массовые действия,
// импорт и выгрузка — в catalogAdmin.test.mjs.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/app/admin-new/studio-scenes/scenesStages.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ALL_SCENES_PATH,
  BLOCKERS,
  BULK_ACTIONS,
  BULK_PATH,
  CHECK_PATH,
  DEFAULT_LIMITS,
  EXPORT_PATH,
  IMPORT_PATH,
  NO_FILTERS,
  blockersOf,
  blockersText,
  createBody,
  draftBody,
  filterScenes,
  filtersActive,
  formBlockers,
  formFromScene,
  newSceneForm,
  notArchived,
  parseBulkActions,
  parseList,
  parseScene,
  parseTag,
  sceneChanges,
  slugProblem,
  sortScenes,
  splitPublish,
  stageCounts,
  stageLabel,
  stageNote,
  tagPath,
  validateDraft,
  validateScene,
} from "./scenesAdmin.ts";

const L = DEFAULT_LIMITS;
const ASPECTS = ["16:9", "9:16", "1:1"];
const VIDEO = { state: "ready", notes: [], video: "/media/a.mp4", clip: null, poster: null, thumb: null };

// Строка сцены — как её собирает core/cartoon/panel.py (scene_row) после ТЗ «300 сцен».
const row = (over = {}) => ({
  id: 7,
  slug: "rooftop-run",
  title: "Бег по крышам",
  subtitle: "",
  section_id: 2,
  audience: "kids",
  is_active: false,
  sort_order: 20,
  aspect_ratio: "16:9",
  duration: 5,
  scene_prompt: "The character runs across rooftops",
  motion_prompt: "",
  state: "unpublished",
  preview: VIDEO,
  stage: "ready",
  publish_blockers: [],
  tag_ids: [10, 11],
  technique_id: 40,
  description: "Герой убегает от погони по крышам",
  cast: "герой и голуби",
  admin_note: "снять вторую версию",
  usage_count: 12,
  tested: true,
  tested_at: "2026-12-07T10:00:00+06:00",
  archived_at: null,
  created_at: "2026-12-01T10:00:00+06:00",
  ...over,
});
const scene = (over = {}) => parseScene(row(over));

test("пути ТЗ «300 сцен»: список с архивом, проверка, массовые действия, выгрузка, импорт, рубрики", () => {
  assert.equal(ALL_SCENES_PATH, "manage/studio/scenes/?stage=all");
  assert.equal(CHECK_PATH, "manage/studio/scenes/check/");
  assert.equal(BULK_PATH, "manage/studio/scenes/bulk/");
  assert.equal(EXPORT_PATH, "manage/studio/scenes/export/");
  assert.equal(IMPORT_PATH, "manage/studio/scenes/import/");
  assert.equal(tagPath(5), "manage/studio/tags/5/");
});

test("parseScene: этап, чего не хватает, рубрики, приём, описание, персонажи, заметка, запуски", () => {
  const s = parseScene(row({ tag_ids: [11, 10, "x", 10, -1, 0] }));
  assert.equal(s.stage, "ready");
  assert.deepEqual(s.publishBlockers, []);
  assert.deepEqual(s.tagIds, [10, 11], "по возрастанию, без повторов и мусора");
  assert.equal(s.techniqueId, 40);
  assert.equal(s.description, "Герой убегает от погони по крышам");
  assert.equal(s.cast, "герой и голуби");
  assert.equal(s.adminNote, "снять вторую версию");
  assert.equal(s.usageCount, 12);
  assert.equal(s.tested, true);
  assert.equal(s.archivedAt, "");
  assert.equal(parseScene(row({ technique_id: 0, usage_count: -3 })).techniqueId, null);
  assert.equal(parseScene(row({ usage_count: -3 })).usageCount, 0);
  assert.equal(parseScene(row({ tested: "true" })).tested, false, "строка \"true\" — не отметка");
});

test("parseScene: ответ без этапа (старый сервер) — этап и пробелы тем же правилом, что preset_stage", () => {
  const bare = parseScene({ id: 1 });
  assert.equal(bare.stage, "draft");
  assert.deepEqual(bare.publishBlockers, [BLOCKERS.prompt, BLOCKERS.preview, BLOCKERS.tested]);
  assert.deepEqual(bare.tagIds, []);
  const ready = parseScene({ id: 2, scene_prompt: "The character", preview: { video: "/a.mp4" }, tested: true });
  assert.equal(ready.stage, "ready");
  assert.deepEqual(ready.publishBlockers, []);
  assert.equal(parseScene({ id: 3, is_active: true }).stage, "published");
  const archived = parseScene({
    id: 4,
    scene_prompt: "x",
    preview: { video: "/a.mp4" },
    tested: true,
    archived_at: "2026-12-01T00:00:00Z",
  });
  assert.equal(archived.stage, "archived");
  assert.deepEqual(archived.publishBlockers, [BLOCKERS.archived]);
  // Этап и список сервера — главнее своего расчёта.
  assert.equal(parseScene({ id: 5, stage: "ready" }).stage, "ready");
  assert.deepEqual(parseScene({ id: 6, publish_blockers: ["Нет превью", "", 5] }).publishBlockers, ["Нет превью"]);
});

test("blockersOf: те же слова и порядок, что panel.publish_blockers", () => {
  assert.deepEqual(blockersOf({ archived: false, prompt: "x", preview: true, tested: true }), []);
  assert.deepEqual(blockersOf({ archived: true, prompt: "  ", preview: false, tested: false }), [
    "Сцена в архиве — сначала верните её из архива",
    "Нет промпта сцены",
    "Нет превью",
    "Нет отметки «Тестовая генерация проверена»",
  ]);
});

test("parseTag: направление обязано быть знакомым; у приёма и у самой себя категории нет", () => {
  assert.equal(parseTag({ id: 1, kind: "mood" }), null);
  assert.equal(parseTag({ kind: "format" }), null);
  assert.equal(parseTag({ id: 2, kind: "technique", parent_id: 1 }).parentId, null);
  assert.equal(parseTag({ id: 3, kind: "format", parent_id: 3 }).parentId, null);
  const sub = parseTag({ id: 4, kind: "theme", parent_id: 1, title: "Дети", scenes: -2 });
  assert.equal(sub.parentId, 1);
  assert.equal(sub.visible, true, "скрыта — только при явном false");
  assert.equal(sub.scenes, 0);
  assert.equal(parseTag({ id: 5, kind: "theme", is_active: false }).visible, false);
});

test("parseList: рубрики, этапы и массовые действия; без них — запасные", () => {
  const list = parseList({
    results: [row()],
    tags: [{ id: 10, kind: "format", title: "Скетчи" }, { id: 10, kind: "format" }, { id: 11, kind: "nope" }],
    stages: [{ key: "archived", label: "Архивные" }, { key: "weird", label: "?" }],
    bulk_actions: [
      { key: "publish", label: "Опубликовать" },
      { key: "publish", label: "дубль" },
      { key: "", label: "пусто" },
    ],
    limits: { tags_max: 20, description_max: 500 },
  });
  assert.deepEqual(
    list.tags.map((t) => t.id),
    [10],
  );
  assert.deepEqual(
    list.stages.map((o) => [o.key, o.label]),
    [
      ["draft", "Черновики"],
      ["ready", "Готовы к публикации"],
      ["published", "Опубликованы"],
      ["archived", "Архивные"],
    ],
  );
  assert.deepEqual(list.bulkActions, [{ key: "publish", label: "Опубликовать" }]);
  assert.equal(list.limits.tagsMax, 20);
  assert.equal(list.limits.descriptionMax, 500);
  assert.equal(list.limits.castMax, L.castMax);
  const bare = parseList({ results: [] });
  assert.deepEqual(bare.tags, []);
  assert.equal(bare.stages.length, 4);
  assert.deepEqual(bare.bulkActions, BULK_ACTIONS);
  assert.deepEqual(parseBulkActions([{ key: "archive" }]), [{ key: "archive", label: "archive" }]);
});

/* ---------------------------------------------------------------- фильтры и порядок */

const library = () => [
  scene({ id: 1, stage: "draft", tag_ids: [10, 11], technique_id: 40, title: "Погоня" }),
  scene({ id: 2, stage: "ready", tag_ids: [10, 12], technique_id: null, title: "Атака" }),
  scene({ id: 3, stage: "published", is_active: true, tag_ids: [30], technique_id: 41, title: "Бал" }),
  scene({ id: 4, stage: "archived", archived_at: "2026-12-05T00:00:00Z", tag_ids: [], technique_id: null }),
  scene({ id: 5, stage: "draft", tag_ids: [], technique_id: null, description: "Кот ловит лазерную точку", cast: "кот и бабушка" }),
];
const FAMILY = new Map([
  [10, [11, 12]],
  [30, [31]],
]);
const ids = (f, family = FAMILY) => filterScenes(library(), { ...NO_FILTERS, ...f }, family).map((s) => s.id);

test("фильтр этапа: по умолчанию без архива; архив — отдельным этапом или со всеми", () => {
  assert.deepEqual(ids({}), [1, 2, 3, 5]);
  assert.deepEqual(ids({ stage: "all" }), [1, 2, 3, 4, 5]);
  assert.deepEqual(ids({ stage: "archived" }), [4]);
  assert.deepEqual(ids({ stage: "draft" }), [1, 5]);
  assert.deepEqual(ids({ stage: "ready" }), [2]);
  assert.deepEqual(ids({ stage: "published" }), [3]);
  assert.equal(filtersActive({ ...NO_FILTERS, stage: "all" }), true);
  assert.equal(filtersActive({ ...NO_FILTERS, tag: "untagged" }), true);
  assert.equal(filtersActive({ ...NO_FILTERS, technique: "none" }), true);
});

test("фильтр рубрики: категория находит и сцены своих подтем; без рубрик; приём и «без приёма»", () => {
  assert.deepEqual(ids({ tag: 10 }), [1, 2]);
  assert.deepEqual(ids({ tag: 12 }), [2], "подтема — только свои сцены");
  assert.deepEqual(ids({ tag: 31 }), [], "подтема не находит сцены одной категории");
  assert.deepEqual(ids({ tag: "untagged" }), [5]);
  assert.deepEqual(ids({ tag: "untagged", stage: "all" }), [4, 5]);
  assert.deepEqual(ids({ technique: 40 }), [1]);
  assert.deepEqual(ids({ technique: "none" }), [2, 5]);
  assert.deepEqual(ids({ tag: 10, technique: "none" }), [2]);
  // Без семейства категория находит только сцены, где отмечена она сама (сервер её всегда ставит).
  assert.deepEqual(ids({ tag: 30 }, undefined), [3]);
});

test("поиск: и по описанию, и по персонажам", () => {
  assert.deepEqual(ids({ q: "лазерн" }), [5]);
  assert.deepEqual(ids({ q: "БАБУШКА" }), [5]);
});

test("stageCounts и notArchived: числа для чипов этапа и карточек", () => {
  assert.deepEqual(stageCounts(library()), { active: 4, all: 5, draft: 2, ready: 1, published: 1, archived: 1 });
  assert.deepEqual(
    notArchived(library()).map((s) => s.id),
    [1, 2, 3, 5],
  );
});

test("sortScenes: по названию, по популярности, новые; «по порядку» — как есть", () => {
  const list = [
    scene({ id: 1, title: "Ёлка", usage_count: 3, sort_order: 20, created_at: "2026-12-01T10:00:00Z" }),
    scene({ id: 2, title: "Атака", usage_count: 9, sort_order: 50, created_at: "2026-12-03T10:00:00Z" }),
    scene({ id: 3, title: "Бал", usage_count: 3, sort_order: 10, created_at: "" }),
    scene({ id: 4, title: "бал", usage_count: 0, sort_order: 10, created_at: "2026-12-03T10:00:00Z" }),
  ];
  const order = (sort) => sortScenes(list, sort).map((s) => s.id);
  assert.deepEqual(order("title"), [2, 3, 4, 1]);
  assert.deepEqual(order("usage"), [2, 3, 1, 4], "при равных запусках — порядок библиотеки");
  assert.deepEqual(order("new"), [4, 2, 1, 3], "при равной дате — новее номер; без даты — в конце");
  assert.deepEqual(order("order"), [1, 2, 3, 4]);
  assert.notEqual(sortScenes(list, "order"), list, "копия, а не тот же массив");
});

test("метки этапа: черновик говорит, чего не хватает; итог сохранения — что дальше", () => {
  const draft = { stage: "draft", publishBlockers: [BLOCKERS.preview, BLOCKERS.tested] };
  assert.equal(blockersText(draft.publishBlockers), "нет превью; нет отметки «Тестовая генерация проверена»");
  assert.deepEqual(stageLabel(draft), {
    tone: "muted",
    label: "Черновик",
    title: "Для публикации не хватает: нет превью; нет отметки «Тестовая генерация проверена»",
  });
  assert.equal(stageLabel({ stage: "ready", publishBlockers: [] }).label, "Готова");
  assert.equal(stageLabel({ stage: "published", publishBlockers: [] }).tone, "accent");
  assert.equal(stageLabel({ stage: "archived", publishBlockers: [BLOCKERS.archived] }).label, "В архиве");
  assert.equal(stageNote(draft), "Для публикации не хватает: нет превью; нет отметки «Тестовая генерация проверена».");
  assert.equal(stageNote({ stage: "ready", publishBlockers: [] }), "Всё готово — сцену можно публиковать.");
  assert.equal(stageNote({ stage: "published", publishBlockers: [] }), "");
});

/* ---------------------------------------------------------------- форма сцены */

test("newSceneForm: черновик; рубрика (с категорией) и приём — из фильтров", () => {
  const parents = new Map([[11, 10]]);
  const form = newSceneForm(L, { ...NO_FILTERS, tag: 11, technique: 40 }, parents);
  assert.deepEqual(form.tagIds, [10, 11]);
  assert.equal(form.techniqueId, 40);
  assert.equal(form.tested, false);
  assert.equal(form.archived, false);
  assert.deepEqual(newSceneForm(L, { ...NO_FILTERS, tag: 10 }, parents).tagIds, [10]);
  assert.deepEqual(newSceneForm(L, { ...NO_FILTERS, tag: "untagged", technique: "none" }).tagIds, []);
  assert.equal(newSceneForm(L, { ...NO_FILTERS, technique: "none" }).techniqueId, null);
});

test("formFromScene: архив — из этапа; рубрики — копией", () => {
  const s = scene({ stage: "archived", archived_at: "2026-12-05T00:00:00Z" });
  const form = formFromScene(s);
  assert.equal(form.archived, true);
  assert.deepEqual(form.tagIds, s.tagIds);
  assert.notEqual(form.tagIds, s.tagIds);
  assert.equal(formFromScene(scene()).archived, false);
});

const filled = (over = {}) => ({ ...newSceneForm(L), title: "Полёт", ...over });

test("validateDraft: черновик без промпта можно; длины описания, персонажей, заметки и число рубрик", () => {
  assert.equal(validateDraft(filled(), L, ASPECTS, true), null);
  assert.match(validateScene(filled(), L, ASPECTS, true), /^Промпт сцены обязателен/, "строгая проверка — как была");
  assert.equal(validateDraft(filled({ description: "я".repeat(1001) }), L, ASPECTS, true), "Описание длиннее 1000 символов");
  assert.equal(validateDraft(filled({ description: `${"я".repeat(500)}      ${"я".repeat(499)}` }), L, ASPECTS, true), null);
  assert.equal(validateDraft(filled({ cast: "я".repeat(161) }), L, ASPECTS, true), "Персонажи длиннее 160 символов");
  assert.equal(validateDraft(filled({ adminNote: "я".repeat(4001) }), L, ASPECTS, true), "Заметка длиннее 4000 символов");
  const tags = Array.from({ length: 41 }, (_, i) => i + 1);
  assert.equal(validateDraft(filled({ tagIds: tags }), L, ASPECTS, true), "Не больше 40 рубрик у одной сцены");
  assert.equal(validateDraft(filled({ title: " " }), L, ASPECTS, true), "Название обязательно");
});

test("draftBody: без is_active (новая — всегда черновик), со всем каталогом сразу", () => {
  const body = draftBody(
    filled({
      tagIds: [11, 10, 11],
      techniqueId: 40,
      description: "  Герой  летит ",
      cast: " герой ",
      adminNote: "  заметка\n  вторая строка ",
      tested: true,
      published: true,
    }),
    L,
  );
  assert.equal("is_active" in body, false);
  assert.deepEqual(body.tag_ids, [10, 11]);
  assert.equal(body.technique_id, 40);
  assert.equal(body.description, "Герой летит");
  assert.equal(body.cast, "герой");
  assert.equal(body.admin_note, "заметка\n  вторая строка", "заметку сервер не схлопывает — только обрезает");
  assert.equal(body.tested, true);
  assert.equal(body.title, "Полёт");
  assert.equal(body.scene_prompt, "");
  // Прежнее тело осталось прежним.
  assert.equal(createBody(filled(), L).is_active, false);
});

test("sceneChanges: рубрики без учёта порядка, приём, тест, описание; архив снимает публикацию сам", () => {
  const s = scene();
  const form = formFromScene(s);
  assert.deepEqual(sceneChanges(s, { ...form, tagIds: [11, 10] }, L), {});
  assert.deepEqual(sceneChanges(s, { ...form, tagIds: [10, 11, 30] }, L), { tag_ids: [10, 11, 30] });
  assert.deepEqual(sceneChanges(s, { ...form, techniqueId: null, tested: false }, L), {
    technique_id: null,
    tested: false,
  });
  assert.deepEqual(sceneChanges(s, { ...form, description: " Герой  убегает от погони по крышам " }, L), {});
  assert.deepEqual(sceneChanges(s, { ...form, cast: "голуби", adminNote: "" }, L), { cast: "голуби", admin_note: "" });
  assert.deepEqual(sceneChanges(s, { ...form, archived: true }, L), { archived: true });
  assert.deepEqual(sceneChanges(s, { ...form, archived: true, published: true }, L), { archived: true });
  const archived = scene({ stage: "archived", archived_at: "2026-12-05T00:00:00Z" });
  assert.deepEqual(sceneChanges(archived, { ...formFromScene(archived), archived: false }, L), { archived: false });
});

test("splitPublish: с новым роликом публикация — последним запросом", () => {
  assert.deepEqual(splitPublish({ title: "А", is_active: true }, true), { first: { title: "А" }, publish: true });
  assert.deepEqual(splitPublish({ is_active: true }, true), { first: {}, publish: true });
  assert.deepEqual(splitPublish({ title: "А", is_active: true }, false), {
    first: { title: "А", is_active: true },
    publish: false,
  });
  assert.deepEqual(splitPublish({ is_active: false }, true), { first: { is_active: false }, publish: false });
});

test("formBlockers и slugProblem", () => {
  const form = { archived: false, scenePrompt: "The character", tested: true };
  assert.deepEqual(formBlockers(form, true), []);
  assert.deepEqual(formBlockers({ ...form, tested: false }, false), [BLOCKERS.preview, BLOCKERS.tested]);
  assert.deepEqual(formBlockers({ ...form, archived: true, scenePrompt: " " }, true), [BLOCKERS.archived, BLOCKERS.prompt]);
  assert.equal(slugProblem("night-flight", L), null);
  assert.match(slugProblem("Night", L), /^Код — латиница/);
  assert.match(slugProblem("a".repeat(141), L), /до 140 символов/);
});

/* ---------------------------------------------------------------- страница */

test("страница: список и опрос — вместе с архивом; рубрики и массовые действия подключены", () => {
  const page = readFileSync(new URL("./page.tsx", import.meta.url), "utf8");
  // Без ?stage=all сервер архив прячет: опрос счёл бы архивную сцену удалённой.
  assert.equal(page.match(/fetchData<unknown>\(ALL_SCENES_PATH, "GET"/g)?.length, 2);
  assert.equal(/fetchData<unknown>\(SCENES_PATH, "GET"/.test(page), false);
  assert.match(page, /filterScenes\(board\.scenes, filters, index\.family\)/);
  assert.match(page, /newSceneForm\(board\.limits, filters, index\.parents\)/);
  assert.match(page, /<TagsPanel\b/);
  assert.match(page, /<BulkDialog\b/);
  assert.match(page, /<ImportDialog\b/);
  assert.match(page, /<ExportButtons\b/);
  const dialog = readFileSync(new URL("./SceneDialog.tsx", import.meta.url), "utf8");
  assert.match(dialog, /validateDraft\(/);
  assert.match(dialog, /draftBody\(form, limits\)/);
  assert.match(dialog, /splitPublish\(/);
});
