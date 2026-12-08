// Админка, сцены мультстудии по ТЗ «300 сцен»: рубрики, массовые действия, импорт,
// выгрузка и проверка похожих названий (catalogAdmin.ts).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/app/admin-new/studio-scenes/catalogAdmin.test.mjs
// catalogAdmin.ts импортирует "./scenesAdmin" без расширения — как принято в Next;
// Node так не умеет, поэтому сначала хук, а модули — динамическим import().
import "../../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const c = await import("./catalogAdmin.ts");
const s = await import("./scenesAdmin.ts");

const L = s.DEFAULT_LIMITS;

// Строки рубрик — как их собирает core/cartoon/panel.py (tag_row).
const tagRow = (over = {}) => ({
  id: 1,
  kind: "format",
  parent_id: null,
  slug: "fmt-x",
  title: "X",
  title_en: "",
  title_kg: "",
  emoji: "",
  sort_order: 10,
  is_active: true,
  scenes: 0,
  published: 0,
  ...over,
});

const TAGS = [
  tagRow({ id: 10, slug: "fmt-sketches", title: "Скетчи", emoji: "🎭", sort_order: 10 }),
  tagRow({ id: 11, slug: "fmt-sketches-two", title: "2 персонажа", parent_id: 10, sort_order: 10 }),
  tagRow({ id: 12, slug: "fmt-sketches-mono", title: "Монолог", title_en: "Monologue", parent_id: 10, sort_order: 20 }),
  tagRow({ id: 20, slug: "fmt-clips", title: "Клипы", sort_order: 20 }),
  tagRow({ id: 21, slug: "fmt-clips-tree", title: "Новогодний ёлочный", parent_id: 20, sort_order: 10 }),
  // Подтема, чьей категории нет: встаёт категорией.
  tagRow({ id: 50, slug: "fmt-lost", title: "Потерянная", parent_id: 999, sort_order: 5 }),
  tagRow({ id: 30, kind: "theme", slug: "thm-family", title: "Семья", sort_order: 10 }),
  tagRow({ id: 31, kind: "theme", slug: "thm-family-kids", title: "Дети", parent_id: 30, sort_order: 10 }),
  tagRow({ id: 32, kind: "theme", slug: "thm-family-parents", title: "Родители", parent_id: 30, sort_order: 20, is_active: false }),
  // Подтема темы под категорией формата — чужое направление: тоже категория.
  tagRow({ id: 60, kind: "theme", slug: "thm-odd", title: "Чужая подтема", parent_id: 10, sort_order: 30 }),
  tagRow({ id: 40, kind: "technique", slug: "tech-twist", title: "Твист", sort_order: 10 }),
  tagRow({ id: 41, kind: "technique", slug: "tech-repeat", title: "Повтор", sort_order: 5 }),
];

const tags = () => s.parseTags(TAGS);
const index = () => c.indexTags(tags());
const tag = (id) => tags().find((t) => t.id === id);

/* ---------------------------------------------------------------- дерево */

test("indexTags: категории по порядку, подтемы под своей категорией, связи в обе стороны", () => {
  const ix = index();
  assert.deepEqual(
    ix.tree.format.map((n) => [n.tag.id, n.subs.map((t) => t.id)]),
    [
      [50, []],
      [10, [11, 12]],
      [20, [21]],
    ],
  );
  assert.deepEqual(
    ix.tree.theme.map((n) => [n.tag.id, n.subs.map((t) => t.id)]),
    [
      [30, [31, 32]],
      [60, []],
    ],
  );
  assert.deepEqual(
    ix.tree.technique.map((n) => n.tag.id),
    [41, 40],
    "приёмы — плоско, по порядку",
  );
  assert.deepEqual([...ix.family.get(10)], [11, 12]);
  assert.equal(ix.parents.get(11), 10);
  assert.equal(ix.parents.has(50), false, "категории нет в списке — подтема встаёт категорией");
  assert.equal(ix.parents.has(60), false, "категория другого направления — не её категория");
  assert.equal(ix.byId.get(21).title, "Новогодний ёлочный");
});

test("имена рубрик: со значком; подтема — вместе с категорией, как в выгрузке", () => {
  const ix = index();
  assert.equal(c.tagName(tag(10)), "🎭 Скетчи");
  assert.equal(c.tagName(tag(20)), "Клипы");
  assert.equal(c.tagName({ emoji: "", title: "", slug: "fmt-empty" }), "fmt-empty");
  assert.equal(c.tagFullName(tag(11), ix), "Скетчи / 2 персонажа");
  assert.equal(c.tagFullName(tag(10), ix), "Скетчи");
  assert.equal(c.tagFullName(tag(60), ix), "Чужая подтема");
});

test("searchTree: категория — со всеми подтемами, подтема — с одной своей категорией; ё = е", () => {
  const nodes = index().tree.format;
  const shape = (list) => list.map((n) => [n.tag.id, n.subs.map((t) => t.id)]);
  assert.deepEqual(shape(c.searchTree(nodes, "")), shape(nodes));
  assert.deepEqual(shape(c.searchTree(nodes, "  СКЕТЧ ")), [[10, [11, 12]]]);
  assert.deepEqual(shape(c.searchTree(nodes, "монолог")), [[10, [12]]]);
  assert.deepEqual(shape(c.searchTree(nodes, "monologue")), [[10, [12]]], "и по английскому названию");
  assert.deepEqual(shape(c.searchTree(nodes, "елочн")), [[20, [21]]]);
  assert.deepEqual(shape(c.searchTree(nodes, "fmt-clips")), [[20, [21]]], "и по коду");
  assert.deepEqual(c.searchTree(nodes, "нет такого"), []);
});

test("toggleTag: подтема ставит категорию, снятая категория снимает подтемы; без linked — просто отметки", () => {
  const ix = index();
  assert.deepEqual(c.toggleTag([], 11, true, ix), [10, 11]);
  assert.deepEqual(c.toggleTag([10, 11, 12, 30], 10, false, ix), [30]);
  assert.deepEqual(c.toggleTag([10, 11], 11, false, ix), [10], "снятая подтема категорию оставляет");
  assert.deepEqual(c.toggleTag([30], 30, true, ix), [30], "повторная отметка — без дублей");
  assert.deepEqual(c.toggleTag([], 11, true, ix, false), [11]);
  assert.deepEqual(c.toggleTag([10, 11], 10, false, ix, false), [11]);
  assert.deepEqual(c.withParents([31, 11], ix), [10, 11, 30, 31]);
});

const sc = (over = {}) =>
  s.parseScene({ id: 1, slug: "s", title: "S", is_active: false, preview: { state: "none", video: "" }, ...over });
const VIDEO = { state: "ready", video: "/media/a.mp4" };

test("tagCounts: как у сервера — без архива; опубликованные — с роликом, у приёма — просто опубликованные", () => {
  const scenes = [
    sc({ id: 1, tag_ids: [10, 11], technique_id: 40, is_active: true, preview: VIDEO }),
    sc({ id: 2, tag_ids: [10, 12, 30], technique_id: 40 }),
    sc({ id: 3, tag_ids: [10], is_active: true }),
    sc({ id: 4, tag_ids: [10, 30], technique_id: 41, archived_at: "2026-12-01T10:00:00Z", stage: "archived" }),
  ];
  const counts = c.tagCounts(scenes);
  assert.deepEqual(counts.get(10), { total: 3, published: 1 }, "опубликованная без ролика на сайте не видна");
  assert.deepEqual(counts.get(11), { total: 1, published: 1 });
  assert.deepEqual(counts.get(12), { total: 1, published: 0 });
  assert.deepEqual(counts.get(40), { total: 2, published: 1 });
  assert.equal(counts.get(41), undefined, "архив не считается");
  const all = c.tagCounts(scenes, true);
  assert.deepEqual(all.get(10), { total: 4, published: 1 });
  assert.deepEqual(all.get(41), { total: 1, published: 0 });
});

test("sceneTagGroups и tagOptions: рубрики строки и списка выбора", () => {
  const ix = index();
  const groups = (ids, kind) => c.sceneTagGroups(ids, ix, kind).map((g) => [g.category.id, g.subs.map((t) => t.id)]);
  assert.deepEqual(groups([10, 11, 30], "format"), [[10, [11]]]);
  assert.deepEqual(groups([10, 11, 30], "theme"), [[30, []]]);
  assert.deepEqual(groups([12], "format"), [[10, [12]]], "подтема без категории — всё равно под ней");
  assert.deepEqual(groups([], "format"), []);

  const counts = new Map([[30, { total: 1, published: 0 }]]);
  assert.deepEqual(c.tagOptions(ix, "theme", counts), [
    { id: 30, label: "Семья (1)" },
    { id: 31, label: "   · Дети (0)" },
    { id: 32, label: "   · Родители (0) — скрыта" },
    { id: 60, label: "Чужая подтема (0)" },
  ]);
  assert.deepEqual(
    c.tagOptions(ix, "technique").map((o) => o.label),
    ["Повтор", "Твист"],
  );
});

test("presentTree: для «Убрать рубрики» — только рубрики выбранных сцен", () => {
  const ix = index();
  const counts = new Map([
    [10, { total: 2, published: 0 }],
    [12, { total: 1, published: 0 }],
    [21, { total: 1, published: 0 }],
    [20, { total: 0, published: 0 }],
  ]);
  assert.deepEqual(
    c.presentTree(ix.tree.format, counts).map((n) => [n.tag.id, n.subs.map((t) => t.id)]),
    [
      [10, [12]],
      [20, [21]],
    ],
  );
  assert.deepEqual(c.presentTree(ix.tree.theme, counts), []);
});

test("plural и treeSummary: сколько рубрик — по-русски", () => {
  const forms = ["категория", "категории", "категорий"];
  assert.equal(c.plural(1, forms), "1 категория");
  assert.equal(c.plural(3, forms), "3 категории");
  assert.equal(c.plural(11, forms), "11 категорий");
  assert.equal(c.plural(21, forms), "21 категория");
  assert.equal(c.plural(112, forms), "112 категорий");
  assert.equal(c.plural(0, forms), "0 категорий");
  assert.equal(c.plural(102, ["подтема", "подтемы", "подтем"]), "102 подтемы");
  assert.equal(c.plural(148, ["подтема", "подтемы", "подтем"]), "148 подтем");
  const ix = index();
  assert.equal(c.treeSummary(ix, "format"), "3 категории, 3 подтемы");
  assert.equal(c.treeSummary(ix, "theme"), "2 категории, 2 подтемы");
  assert.equal(c.treeSummary(ix, "technique"), "2 приёма");
});

test("tagHidden и replaceTag", () => {
  const ix = index();
  assert.equal(c.tagHidden(tag(31), ix), false);
  assert.equal(c.tagHidden(tag(32), ix), true);
  const hiddenFamily = c.indexTags(s.parseTags(TAGS.map((t) => (t.id === 30 ? { ...t, is_active: false } : t))));
  assert.equal(c.tagHidden(hiddenFamily.byId.get(31), hiddenFamily), true, "скрытая категория прячет и подтемы");

  const list = tags();
  const renamed = c.replaceTag(list, { ...tag(11), title: "Двое" });
  assert.equal(renamed.length, list.length);
  assert.equal(renamed.find((t) => t.id === 11).title, "Двое");
  assert.equal(c.replaceTag(list, { ...tag(11), id: 99 }).length, list.length + 1);
});

/* ---------------------------------------------------------------- форма рубрики */

test("validateTag: тексты как у сервера", () => {
  const form = { ...c.newTagForm(), title: "Пародии" };
  assert.equal(c.validateTag(form, L, true), null);
  assert.equal(c.validateTag({ ...form, title: "  " }, L, true), "Название рубрики обязательно");
  assert.equal(c.validateTag({ ...form, title: "я".repeat(81) }, L, true), "Название рубрики длиннее 80 символов");
  assert.equal(c.validateTag({ ...form, titleEn: "s".repeat(81) }, L, true), "Название рубрики (EN) длиннее 80 символов");
  assert.equal(c.validateTag({ ...form, emoji: "🎭".repeat(9) }, L, true), "Значок длиннее 8 символов");
  assert.equal(c.validateTag({ ...form, sort: "" }, L, false), "Порядок — целое число от 0 до 100000");
  assert.equal(c.validateTag({ ...form, sort: "абв" }, L, true), "Порядок — целое число от 0 до 100000");
});

test("тела рубрики: новая — целиком (подтема — с категорией), правка — только поменявшееся", () => {
  assert.deepEqual(c.tagCreateBody("format", { ...c.newTagForm(10), title: " 3  персонажа ", emoji: " 👥 " }, L), {
    kind: "format",
    title: "3 персонажа",
    title_en: "",
    title_kg: "",
    emoji: "👥",
    is_active: true,
    parent_id: 10,
  });
  const technique = c.tagCreateBody("technique", { ...c.newTagForm(10), title: "Твист", sort: "15" }, L);
  assert.equal("parent_id" in technique, false, "у приёмов подтем нет");
  assert.equal(technique.sort_order, 15);

  const sub = tag(11);
  assert.deepEqual(c.tagChanges(sub, c.formFromTag(sub), L), {});
  assert.deepEqual(c.tagChanges(sub, { ...c.formFromTag(sub), parentId: 20 }, L), { parent_id: 20 });
  assert.deepEqual(c.tagChanges(sub, { ...c.formFromTag(sub), visible: false, title: "Двое " }, L), {
    title: "Двое",
    is_active: false,
  });
  const twist = tag(40);
  assert.deepEqual(c.tagChanges(twist, { ...c.formFromTag(twist), parentId: 41 }, L), {}, "приём категорию не получает");
});

test("parentChoices: правила сервера — одно направление, один уровень, у приёмов подтем нет", () => {
  const ix = index();
  const ids = (r) => r.options.map((t) => t.id);
  assert.match(c.parentChoices(ix, "technique", null).locked, /нет подтем/);
  assert.match(c.parentChoices(ix, "format", tag(10)).locked, /есть подтемы/);
  assert.deepEqual(ids(c.parentChoices(ix, "format", tag(11))), [50, 10, 20]);
  assert.deepEqual(ids(c.parentChoices(ix, "format", tag(50))), [10, 20], "себе не категория");
  assert.deepEqual(ids(c.parentChoices(ix, "theme", null)), [30, 60]);
  assert.equal(c.parentChoices(ix, "format", null).locked, null);
});

/* ---------------------------------------------------------------- выбор сцен */

test("выбор сцен: действие — только к показанным; после смены фильтров отметка у видимых", () => {
  assert.deepEqual([...c.toggleIds(new Set([1]), [2, 3], true)].sort(), [1, 2, 3]);
  assert.deepEqual([...c.toggleIds(new Set([1, 2, 3]), [1, 3], false)], [2]);
  const shown = [{ id: 1 }, { id: 2 }];
  assert.deepEqual(c.selectionOf(new Set([1, 5]), shown), { ids: [1], state: "some" });
  assert.deepEqual(c.selectionOf(new Set([2, 1]), shown), { ids: [1, 2], state: "all" });
  assert.deepEqual(c.selectionOf(new Set(), shown), { ids: [], state: "none" });
  assert.deepEqual(c.selectionOf(new Set([1]), []), { ids: [], state: "none" });
  assert.deepEqual([...c.keepShown(new Set([1, 5]), shown)], [1]);
});

/* ---------------------------------------------------------------- массовые действия */

test("bulkNeed и bulkHint: что спросить и что сделает сервер", () => {
  assert.equal(c.bulkNeed("add_tags"), "tags");
  assert.equal(c.bulkNeed("remove_tags"), "tags");
  assert.equal(c.bulkNeed("set_technique"), "technique");
  assert.equal(c.bulkNeed("publish"), null);
  for (const action of s.BULK_ACTIONS) assert.notEqual(c.bulkHint(action.key), "", action.key);
  assert.equal(c.bulkHint("nope"), "");
  assert.match(c.bulkHint("publish"), /пропущены с причиной/);
});

test("bulkBody: сцены без повторов, до 500; рубрики — обязательны и до 40; приём — и «без приёма»", () => {
  assert.deepEqual(c.bulkBody("publish", []), { error: "Выберите хотя бы одну сцену" });
  const many = Array.from({ length: 501 }, (_, i) => i + 1);
  assert.match(c.bulkBody("publish", many).error, /Не больше 500 сцен/);
  assert.deepEqual(c.bulkBody("publish", [3, 1, 3]), { body: { ids: [3, 1], action: "publish" } });
  assert.deepEqual(c.bulkBody("add_tags", [1]), { error: "Отметьте хотя бы одну рубрику" });
  assert.deepEqual(c.bulkBody("add_tags", [1], { tagIds: [11, 10, 11] }), {
    body: { ids: [1], action: "add_tags", tag_ids: [10, 11] },
  });
  const tooMany = Array.from({ length: 41 }, (_, i) => i + 1);
  assert.deepEqual(c.bulkBody("remove_tags", [1], { tagIds: tooMany }, 40), { error: "Не больше 40 рубрик за раз" });
  assert.deepEqual(c.bulkBody("set_technique", [1, 2], { techniqueId: null }), {
    body: { ids: [1, 2], action: "set_technique", technique_id: null },
  });
  assert.equal(c.bulkBody("set_technique", [1]).body.technique_id, null);
  assert.equal(c.bulkBody("set_technique", [1], { techniqueId: 40 }).body.technique_id, 40);
  assert.equal("tag_ids" in c.bulkBody("pick", [1], { tagIds: [10] }).body, false, "лишнего не шлём");
});

test("parseBulkResult и bulkSummary: обновлено, без изменений, пропущено с причинами", () => {
  const result = c.parseBulkResult({
    action: "publish",
    updated: 1,
    unchanged: 1,
    skipped: [{ id: 5, title: "Погоня", reason: "Опубликовать нельзя: нет превью" }, { id: 6 }],
    results: [{ id: 1, title: "Полёт", is_active: true, stage: "published" }, { bad: 1 }],
  });
  assert.equal(result.action, "publish");
  assert.deepEqual(result.skipped, [
    { id: 5, title: "Погоня", reason: "Опубликовать нельзя: нет превью" },
    { id: 6, title: "", reason: "Причина не названа" },
  ]);
  assert.deepEqual(
    result.results.map((r) => [r.id, r.stage]),
    [[1, "published"]],
  );
  assert.equal(c.bulkSummary(result), "Обновлено: 1 · без изменений: 1 · пропущено: 2");
  assert.equal(c.parseBulkResult(null), null);
  assert.equal(c.parseBulkResult({ detail: "Действие: add_tags, …" }), null);
});

/* ---------------------------------------------------------------- импорт */

test("importFileError: CSV или JSON, не пустой, до 2 МБ", () => {
  assert.equal(c.importFileError({ name: "scenes.CSV", size: 10 }), null);
  assert.equal(c.importFileError({ name: "scenes.json", size: c.IMPORT_MAX_BYTES }), null);
  assert.match(c.importFileError({ name: "scenes.xlsx", size: 10 }), /CSV или JSON/);
  assert.match(c.importFileError({ name: "scenes.csv", size: 0 }), /пустой/);
  assert.match(c.importFileError({ name: "scenes.csv", size: c.IMPORT_MAX_BYTES + 1 }), /больше 2 МБ/);
});

const REPORT = {
  dry_run: true,
  rows: 3,
  created: 1,
  updated: 1,
  unchanged: 0,
  errors: [{ row: 3, slug: "x", error: "Новой сцене нужно название" }],
  preview: [
    { row: 1, slug: "a", action: "create", title: "А", changes: {} },
    {
      row: 2,
      slug: "b",
      action: "update",
      title: "Б",
      changes: { title: ["Старое", "Новое"], tag_ids: [[10], [10, 11]], bad: "x" },
    },
  ],
};

test("parseImportReport: отчёт проверки и применения; ответ не сервера — null", () => {
  const r = c.parseImportReport(REPORT);
  assert.equal(r.dryRun, true);
  assert.equal(r.rows, 3);
  assert.deepEqual(r.errors, [{ row: 3, slug: "x", error: "Новой сцене нужно название" }]);
  assert.equal(r.preview[0].action, "create");
  assert.deepEqual(r.preview[1].changes, [
    { field: "title", before: "Старое", after: "Новое" },
    { field: "tag_ids", before: [10], after: [10, 11] },
  ]);
  assert.equal(c.importApplicable(r), 2);
  assert.equal(c.importSummary(r), "Строк: 3 · новых: 1 · изменится: 1 · без изменений: 0 · с ошибками: 1");
  const applied = c.parseImportReport({ ...REPORT, dry_run: false, errors: [] });
  assert.equal(c.importSummary(applied), "Строк: 3 · новых: 1 · изменено: 1 · без изменений: 0");
  assert.equal(c.parseImportReport({ detail: "Файл больше 2 МБ" }), null);
  assert.equal(c.parseImportReport(null), null);
});

test("changeText: рубрики — что добавится и уйдёт, приём и аудитория — названиями", () => {
  const ix = index();
  const audiences = [
    { key: "kids", label: "Для детей" },
    { key: "adults", label: "Для взрослых" },
  ];
  const text = (field, before, after) => c.changeText({ field, before, after }, ix, audiences);
  assert.equal(text("tag_ids", [10], [10, 11, 30]), "+ Скетчи / 2 персонажа, + Семья");
  assert.equal(text("tag_ids", [10, 11], [10]), "− Скетчи / 2 персонажа");
  assert.equal(text("tag_ids", [], [77]), "+ №77");
  assert.equal(text("technique_id", null, 40), "пусто → Твист");
  assert.equal(text("audience", "kids", "adults"), "Для детей → Для взрослых");
  assert.equal(text("is_pick", false, true), "нет → да");
  assert.equal(text("title", "Старое", "Новое"), "«Старое» → «Новое»");
  assert.equal(text("sort_order", 10, 20), "10 → 20");
  assert.equal(text("description", "", "x"), "пусто → «x»");
  assert.equal(text("scene_prompt", "", "a".repeat(200)), `пусто → «${"a".repeat(140)}…»`);
  assert.equal(c.IMPORT_FIELDS.tag_ids, "Рубрики");
});

/* ---------------------------------------------------------------- выгрузка */

test("exportPath: фильтры и порядок списка — параметрами сервера", () => {
  assert.equal(c.exportPath("csv", s.NO_FILTERS, "order"), "manage/studio/scenes/export/?format=csv");
  const narrowed = {
    ...s.NO_FILTERS,
    stage: "all",
    section: 2,
    audience: "kids",
    published: "no",
    pick: "yes",
    tag: 10,
    technique: "none",
    q: "  лес  ",
  };
  assert.equal(
    c.exportPath("json", narrowed, "usage"),
    "manage/studio/scenes/export/?format=json&stage=all&section=2&audience=kids&published=0&pick=1&tag=10&technique=none&q=%D0%BB%D0%B5%D1%81&sort=usage",
  );
  assert.equal(c.listParams({ ...s.NO_FILTERS, tag: "untagged", section: "none" }, "order").toString(), "section=none&untagged=1");
  assert.equal(c.listParams({ ...s.NO_FILTERS, stage: "archived", technique: 40 }, "new").toString(), "stage=archived&technique=40&sort=new");
});

test("dispositionName: имя файла от сервера; кодировка RFC 5987; без слэшей; запасное", () => {
  assert.equal(c.dispositionName('attachment; filename="esai-scenes-20261208-1530.csv"', "x.csv"), "esai-scenes-20261208-1530.csv");
  assert.equal(c.dispositionName("attachment; filename*=UTF-8''%D1%81%D1%86%D0%B5%D0%BD%D1%8B.json", "x"), "сцены.json");
  assert.equal(c.dispositionName("attachment; filename*=UTF-8''%E0%A4%A; filename=\"plain.csv\"", "x"), "plain.csv");
  assert.equal(c.dispositionName(null, "esai-scenes.csv"), "esai-scenes.csv");
  assert.equal(c.dispositionName("attachment", "esai-scenes.csv"), "esai-scenes.csv");
  assert.equal(/[\\/]/.test(c.dispositionName('attachment; filename="../../etc/passwd"', "x")), false);
});

test("exportFile: CSV — с BOM для Excel (один), JSON — с отступом сервера; не выгрузка — null", () => {
  assert.deepEqual(c.exportFile("csv", "id;slug\r\n1;a\r\n", 'attachment; filename="x.csv"'), {
    name: "x.csv",
    type: "text/csv;charset=utf-8",
    text: "﻿id;slug\r\n1;a\r\n",
  });
  assert.equal(c.exportFile("csv", "﻿id", null).text, "﻿id");
  assert.equal(c.exportFile("csv", "﻿id", null).name, "esai-scenes.csv");
  const json = c.exportFile("json", [{ id: 1 }], null);
  assert.equal(json.text, '[\n {\n  "id": 1\n }\n]');
  assert.equal(json.type, "application/json;charset=utf-8");
  assert.equal(c.exportFile("json", "<html>", null), null);
  assert.equal(c.exportFile("csv", null, null), null);
  assert.equal(c.exportFile("csv", { detail: "x" }, null), null);
});

/* ---------------------------------------------------------------- похожие названия */

test("checkQuery: название — от 3 букв, код — если набран; без вопроса — пусто", () => {
  assert.equal(c.checkQuery({ title: "Ле", slug: "", exclude: null }), "");
  assert.equal(c.checkQuery({ title: "ab", slug: "  ", exclude: 5 }), "", "один exclude — не вопрос");
  const q = new URLSearchParams(c.checkQuery({ title: "  Полёт   над  ", slug: "", exclude: 7 }));
  assert.equal(q.get("title"), "Полёт над");
  assert.equal(q.get("exclude"), "7");
  assert.equal(q.has("slug"), false);
  assert.equal(c.checkQuery({ title: "", slug: " night-flight ", exclude: null }), "slug=night-flight");
  assert.equal(new URLSearchParams(c.checkQuery({ title: "ёлк", slug: "", exclude: null })).get("title"), "ёлк");
  assert.equal(c.checkPath("title=x"), "manage/studio/scenes/check/?title=x");
});

test("parseCheck: похожие без повторов и мусора; код — свободен или текст отказа", () => {
  const r = c.parseCheck({
    similar: [
      { id: 3, title: "Полёт", slug: "flight", archived: false, same: true },
      { id: 3, title: "дубль" },
      { id: "4" },
      { id: 0 },
      { id: 9, title: "Полёт 2", slug: "flight-2", archived: true },
    ],
    slug: { ok: false, error: "Код «flight» уже занят" },
  });
  assert.deepEqual(r.similar, [
    { id: 3, title: "Полёт", slug: "flight", archived: false, same: true },
    { id: 9, title: "Полёт 2", slug: "flight-2", archived: true, same: false },
  ]);
  assert.deepEqual(r.slug, { ok: false, error: "Код «flight» уже занят" });
  assert.deepEqual(c.parseCheck({ similar: [] }), { similar: [], slug: null });
  assert.equal(c.parseCheck(null), null);
  assert.equal(c.parseCheck("<html>"), null);
});
