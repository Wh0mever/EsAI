// Окно входа мультстудии: тексты клиента (22.12.2026) и дневная норма из админки.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/components/studio/authNote.test.mjs
import "../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import i18next from "i18next";

const { authNote } = await import("./authNote.ts");

/** Настоящий переводчик на настоящем файле языка: формы числа выбирает i18next, как на сайте. */
async function site(lang) {
  const common = JSON.parse(readFileSync(new URL(`../../locales/${lang}/common.json`, import.meta.url), "utf8"));
  const i18n = i18next.createInstance();
  await i18n.init({ lng: lang, resources: { [lang]: { common } }, defaultNS: "common", interpolation: { escapeValue: false } });
  const note = (reason, daily, price) => {
    const { key, count } = authNote(reason, daily, price);
    return i18n.t(key, { count });
  };
  return { note, t: (key) => i18n.t(key) };
}

test("тексты клиента — слово в слово, кнопки прежние", async () => {
  const ru = await site("ru");
  assert.equal(ru.t("studio_ui.auth_character"), "Добавьте своего героя");
  assert.equal(ru.note("character", 5), "Загрузите фото и создайте персонажа для мультфильма");
  assert.equal(ru.t("studio_ui.auth_tryon"), "Посмотрите своего героя в сцене");
  assert.equal(ru.note("tryon", 5), "Получайте до 5 бесплатных кредитов ежедневно и примеряйте своего героя к сценам");
  assert.equal(ru.t("studio_ui.auth_cta"), "Войти");
  assert.equal(ru.t("studio_ui.later"), "Позже");
});

test("число берётся из админки и согласуется со словом", async () => {
  const ru = await site("ru");
  for (const [daily, words] of [[1, "до 1 бесплатного кредита "], [2, "до 2 бесплатных кредитов "], [10, "до 10 бесплатных кредитов "], [21, "до 21 бесплатного кредита "]]) {
    assert.ok(ru.note("tryon", daily).includes(words), ru.note("tryon", daily));
  }
  const en = await site("en");
  assert.ok(en.note("tryon", 1).includes("1 free credit "), en.note("tryon", 1));
  assert.ok(en.note("tryon", 5).includes("5 free credits "), en.note("tryon", 5));
  const kg = await site("kg");
  for (const daily of [1, 3, 5, 21]) assert.ok(kg.note("tryon", daily).includes(String(daily)), kg.note("tryon", daily));
});

test("кыргызский: на месте все четыре формы — какую взять, решает язык браузера, а не сайта", () => {
  const { studio_ui: ui } = JSON.parse(readFileSync(new URL("../../locales/kg/common.json", import.meta.url), "utf8"));
  for (const form of ["one", "few", "many", "other"]) assert.match(ui[`auth_note_tryon_${form}`] ?? "", /\{\{count\}\}/, form);
});

test("нормы не хватает на примерку — не обещаем её; цена неизвестна — слова клиента", async () => {
  const ru = await site("ru");
  const promise = "Получайте до 5 бесплатных кредитов ежедневно и примеряйте своего героя к сценам";
  for (const price of [undefined, 0, 4, 5]) assert.equal(ru.note("tryon", 5, price), promise, String(price));
  const plain = "Посмотрите, как ваш персонаж будет выглядеть в выбранной сцене";
  assert.equal(ru.note("tryon", 5, 6), plain);
  assert.equal(ru.note("tryon", 1, 5), plain);
});

test("норма неизвестна или выключена — кредиты не обещаем ни на одном языке", async () => {
  for (const [lang, promise] of [["ru", /кредит/i], ["en", /credit/i], ["kg", /кредит/i]]) {
    const { note, t } = await site(lang);
    for (const daily of [undefined, 0]) {
      assert.doesNotMatch(note("tryon", daily), promise, lang);
      assert.equal(note("tryon", daily), t("studio_ui.try_on_note"), lang);
    }
  }
});

test("другие окна входа число не трогает", async () => {
  const ru = await site("ru");
  for (const reason of ["scene", "render"]) {
    assert.equal(ru.note(reason, 5), ru.t("studio_ui.auth_note_keep"));
    assert.match(ru.note(reason, 5), /^Герой и лента сохранятся/);
  }
});

test("страница передаёт окну норму и цену, а окно — число переводчику", () => {
  const read = (file) => readFileSync(new URL(file, import.meta.url), "utf8");
  const page = read("./CartoonStudio.tsx");
  assert.match(page, /useBonusSettings\(s\.dialogs\.authFor\)/, "окно открылось после сбоя — норму спрашиваем снова");
  assert.match(page, /dailyCredits=\{bonus\.daily_free_credits\}\s+tryOnPrice=\{s\.timeline\.frameCredits\}/);
  const dialog = read("./StudioDialogs.tsx");
  assert.match(dialog, /authNote\(reason, dailyCredits, tryOnPrice\)/);
  assert.match(dialog, /title=\{title \|\| t\(titleKey\)\}/, "видеостудия приходит со своим заголовком");
  assert.match(dialog, /\{note \|\| t\(noteKey, \{ count \}\)\}/, "и со своим пояснением");
});
