// Герой гостя (ТЗ Fara 22.12.2026): загрузка фото без входа, отказы сервера, лента без пропавшего героя.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/components/studio/*.test.mjs
import "../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { HERO_FILE_MAX, heroUploadRefusal } = await import("./library/heroUpload.ts");
const { keepHeroes } = await import("../../lib/studioDraft.ts");
const { authNote } = await import("./authNote.ts");

const read = (file) => readFileSync(new URL(file, import.meta.url), "utf8").replace(/\r\n/g, "\n");
const locale = (lang) => JSON.parse(read(`../../locales/${lang}/common.json`));
const ui = (lang) => locale(lang).studio_ui;

// ---------------------------------------------------------------- отказ загрузке

test("нужен вход — зовём окно, а не пишем красную строку", () => {
  const detail = "Войдите, чтобы загрузить своего персонажа";
  // 401 — так отвечал сервер до этой задачи и отвечает вкладке без ключа браузера.
  for (const [status, reason] of [[403, "off"], [403, "daily_cap"], [403, "ip_limit"], [403, "disk"], [401, undefined]]) {
    assert.deepEqual(heroUploadRefusal("ru", status, { detail, need_auth: true, reason }), { auth: "character" }, String(reason));
  }
  // Сервер откатили на прежний код, а сайт уже новый: пометки need_auth в ответе нет.
  assert.deepEqual(heroUploadRefusal("ru", 401, { detail }), { auth: "character" });
  // Лимит на браузер: «загрузите фото» тут не объяснило бы, почему не вышло.
  assert.deepEqual(heroUploadRefusal("ru", 403, { need_auth: true, reason: "device_limit" }), { auth: "more" });
});

test("причина отказа — на языке человека, слова сервера только по-русски", () => {
  const body = { detail: "Фото слишком большое по разрешению (больше 65 Мп).", error_code: "too_many_pixels" };
  assert.deepEqual(heroUploadRefusal("ru", 400, body), { error: "studio_ui.err_photo_pixels", text: body.detail });
  assert.deepEqual(heroUploadRefusal("ru-RU", 400, body), { error: "studio_ui.err_photo_pixels", text: body.detail });
  for (const lang of ["en", "ky", "kg"]) assert.deepEqual(heroUploadRefusal(lang, 400, body), { error: "studio_ui.err_photo_pixels" }, lang);
  assert.deepEqual(heroUploadRefusal("en", 400, { error_code: "bad_image" }), { error: "studio_ui.err_photo_bad" });
  assert.deepEqual(heroUploadRefusal("en", 400, { error_code: "file_too_large" }), { error: "studio_ui.err_photo_big" });
});

test("ответы без наших слов: nginx, лимит запросов, обрыв связи, чужая страница", () => {
  assert.deepEqual(heroUploadRefusal("ru", 413, "<html>413 Request Entity Too Large</html>"), { error: "studio_ui.err_photo_big" });
  assert.deepEqual(heroUploadRefusal("ru", 429, { detail: "Request was throttled." }), { error: "studio_ui.err_photo_busy" });
  assert.deepEqual(heroUploadRefusal("ru", 429, { detail: "Сейчас обрабатывается много фото", error_code: "throttled" }), { error: "studio_ui.err_photo_busy" });
  for (const body of [null, undefined, "", "Bad gateway", { detail: 5 }, []]) {
    assert.deepEqual(heroUploadRefusal("ru", 0, body), { error: "studio_ui.err_upload" }, JSON.stringify(body));
  }
});

test("предел размера — как у сервера", () => {
  assert.equal(HERO_FILE_MAX, 15 * 1024 * 1024);
  assert.match(read("../../../../core/cartoon/views.py"), /^CHARACTER_UPLOAD_MAX_BYTES = 15 \* 1024 \* 1024$/m);
});

test("все новые тексты есть на трёх языках", () => {
  const keys = ["auth_draw", "auth_note_draw", "auth_more", "auth_note_more", "err_photo_bad", "err_photo_big", "err_photo_pixels", "err_photo_busy", "see_ready_note"];
  const [ru, en, kg] = ["ru", "en", "kg"].map(ui);
  for (const key of keys) {
    for (const [lang, texts] of [["ru", ru], ["en", en], ["kg", kg]]) assert.ok(texts[key]?.trim(), `${lang}: ${key}`);
    assert.doesNotMatch(en[key], /[а-яё]/i, key);
    assert.notEqual(kg[key], ru[key], key);
  }
  for (const [reason, key] of [["draw", "studio_ui.auth_note_draw"], ["more", "studio_ui.auth_note_more"]]) {
    assert.equal(authNote(reason, 5, 5).key, key);
  }
});

test("подсказка над сценами называет кнопку её словами", () => {
  for (const lang of ["ru", "en", "kg"]) {
    const t = ui(lang);
    for (const key of ["welcome_scene_note", "see_ready_note"]) assert.ok(t[key].includes(t.try_on), `${lang}: ${key}`);
  }
});

test("приветственное окно: герой уже загружен — фото не просим", () => {
  const [ru, en, kg] = ["ru", "en", "kg"].map((lang) => locale(lang).welcome);
  for (const key of ["hero_ready_title", "hero_ready_text"]) {
    for (const [lang, texts] of [["ru", ru], ["en", en], ["kg", kg]]) assert.ok(texts[key]?.trim(), `${lang}: ${key}`);
    assert.doesNotMatch(en[key], /[а-яё]/i, key);
    assert.notEqual(kg[key], ru[key], key);
  }
  assert.doesNotMatch(ru.hero_ready_text, /загрузи/i);
  assert.doesNotMatch(en.hero_ready_text, /upload/i);
  assert.doesNotMatch(kg.hero_ready_text, /жүктө/i);
});

// ---------------------------------------------------------------- лента без пропавшего героя

const draft = (main, ...heroes) => ({
  character_id: main,
  aspect: "16:9",
  scenes: heroes.map((id, i) => ({ key: `k${i}`, preset_id: i + 1, character_id: id })),
});
const heroesOf = (d) => [d.character_id, d.scenes.map((s) => s.character_id)];

test("герои на месте — лента та же самая", () => {
  const d = draft(7, 7, 9);
  assert.equal(keepHeroes(d, new Set([7, 9, 1]), [1]), d);
});

test("главного героя нет — им становится герой сцены, сцены целы", () => {
  const d = keepHeroes(draft(7, 7, 9), new Set([9, 1]), [1]);
  assert.deepEqual(heroesOf(d), [9, [null, 9]]);
  assert.deepEqual(d.scenes.map((s) => s.preset_id), [1, 2]);
});

test("в сценах живых героев нет — берём запасного, первого из живых", () => {
  assert.deepEqual(heroesOf(keepHeroes(draft(7, 7), new Set([1, 2]), [null, 5, undefined, 2, 1])), [2, [null]]);
});

test("заменить некем — лента остаётся, но без героя", () => {
  assert.deepEqual(heroesOf(keepHeroes(draft(7, 7), new Set(), [])), [null, [null]]);
  // Чужой номер (вход случился в другом аккаунте) — то же самое.
  assert.deepEqual(heroesOf(keepHeroes(draft(7), new Set([1]), [])), [null, []]);
});

test("герой только у одной сцены пропал — её играет главный", () => {
  assert.deepEqual(heroesOf(keepHeroes(draft(1, 1, 7), new Set([1]), [])), [1, [1, null]]);
});

// ---------------------------------------------------------------- разметка и запросы

test("карточка героя: две соседние кнопки, а не кнопка в кнопке", () => {
  const card = read("./library/HeroCard.tsx");
  const body = card.slice(card.indexOf("export default function HeroCard"), card.indexOf("export type HeroActionCardProps"));
  let depth = 0;
  for (const [tag] of body.matchAll(/<button\b|<\/button>/g)) {
    depth += tag === "</button>" ? -1 : 1;
    assert.ok(depth <= 1, "кнопка внутри кнопки");
  }
  assert.equal(depth, 0);
  assert.match(body, /onClick=\{\(\) => onSee\(character\)\}/);
  assert.match(body, /\{t\("studio_ui\.try_on"\)\}/);
});

test("ключ браузера при загрузке и удалении шлёт только гость", () => {
  const picker = read("./CharacterPicker.tsx");
  assert.match(picker, /const guestKey = \(\) => \(authed \? undefined : deviceKeyHeader\(\)\);/);
  assert.equal(picker.match(/deviceKeyHeader\(\)/g).length, 1);
  assert.match(picker, /"POST", fd, authed, guestKey\(\)/);
  // Вошли в соседней вкладке: герой уже в аккаунте, удалять его надо от имени человека.
  assert.match(picker, /"DELETE", null, true, guestKey\(\)/);
});

test("цепочка «карточка героя → каталог сцен → вход» не разорвана", () => {
  const [studio, hook, picker] = ["./CartoonStudio.tsx", "./useCartoonStudio.ts", "./CharacterPicker.tsx"].map(read);
  // Кнопка карточки ведёт к сценам, а не просто выбирает героя.
  assert.match(studio, /onSee=\{actions\.seeHero\}/);
  assert.match(hook, /const seeHero = [\s\S]{0,900}?setPicking\(\{ see: seeing \+ 1 \}\);/);
  assert.match(hook, /const place = scenesRef\.current \?\? libraryRef\.current;\s+place\?\.scrollIntoView\(/);
  assert.match(read("./SceneLibrary.tsx"), /t\(someReady \? "studio_ui\.see_ready_note" : "studio_ui\.welcome_scene_note"\)/);
  // «Нужен вход» — окно с этим поводом, остальное — строка, и её видно.
  assert.match(picker, /if \("auth" in refused\) onNeedAuth\?\.\(refused\.auth\);/);
  assert.match(studio, /onNeedAuth=\{\(reason\) => actions\.openAuth\(reason\)\}/);
  assert.match(picker, /if \(error\) errorRef\.current\?\.scrollIntoView\(/);
  // Героя гостя сервер узнаёт по ключу браузера: в списке героев и в их готовых кадрах.
  assert.equal(hook.match(/"GET", null, true, deviceKeyHeader\(\)/g).length, 2);
  // Пропавшего героя в ленте заменяем при открытии (гость и вошедший) и при удалении.
  assert.equal(hook.match(/healed\(loadDraft\(\), /g).length, 2);
  assert.match(hook, /heroDeleted: \(id\) => \{[\s\S]{0,800}?return keepHeroes\(d, /);
});

test("приветственное окно узнаёт о герое до показа, но студию вечно не ждёт", () => {
  const gate = read("../onboarding/WelcomeGate.tsx");
  assert.match(gate, /Promise\.race\(\[asked, pause\(START_WAIT_MS\)\]\)/);
  assert.match(gate, /setStart\(answer\?\.ok \? answer\.data : null\);/);
  // Мелькнуло на уходе со страницы — не показано: флаг снимают закрытие окна и три секунды на экране.
  assert.doesNotMatch(gate, /clearWelcome\(\);\s+setStart/);
  assert.match(gate, /const close = useCallback\(\(\) => \{\s+clearWelcome\(\);/);
  assert.match(read("../onboarding/WelcomeHeroModal.tsx"), /const seen = window\.setTimeout\(clearWelcome, SEEN_MS\);/);
  assert.match(read("../onboarding/WelcomeHeroModal.tsx"), /const heroReady = start\?\.own_hero === true;/);
});

test("браузер закрыл хранилища — ключ один на всю страницу, иначе сервер не узнает героя", async () => {
  const closed = () => {
    throw new Error("SecurityError");
  };
  globalThis.window = { localStorage: { getItem: closed, setItem: closed }, location: { protocol: "https:" } };
  try {
    const { deviceKeyHeader } = await import("../../tools/deviceKey.ts");
    const key = deviceKeyHeader()["X-Device-Key"];
    assert.ok(key.length >= 16);
    assert.equal(deviceKeyHeader()["X-Device-Key"], key);
  } finally {
    delete globalThis.window;
  }
});
