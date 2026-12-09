// Переводы статей в админке (blogI18n.ts).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/app/admin-new/blog/blogI18n.test.mjs
import "../../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const m = await import("./blogI18n.ts");

test("подписи состояний", () => {
  assert.equal(m.stateInfo("ok").tone, "ok");
  assert.equal(m.stateInfo("stub").label, "Заглушка");
  assert.equal(m.stateInfo("stale").tone, "warn");
  assert.equal(m.stateInfo(undefined).label, "Нет перевода");
  assert.equal(m.stateInfo("непонятно").label, "Нет перевода");
  assert.equal(m.needsTranslation("ok"), false);
  assert.equal(m.needsTranslation("partial"), true);
});

test("форма перевода из ответа сервера", () => {
  const form = m.langFormFrom({ title_en: "T", content_en: "C", excerpt_kg: "Э", title_kg: null });
  assert.deepEqual(form, { en: { title: "T", excerpt: "", content: "C" }, kg: { title: "", excerpt: "Э", content: "" } });
});

test("отправляем только изменённые поля перевода", () => {
  const orig = m.langFormFrom({ title_en: "T", content_en: "C", content_kg: "К" });
  const form = structuredClone(orig);
  assert.deepEqual(m.changedLangFields(form, orig), {});
  assert.equal(m.langDirty(form, orig, "en"), false);
  form.en.title = "New";
  form.kg.content = "";
  assert.deepEqual(m.changedLangFields(form, orig), { title_en: "New", content_kg: "" });
  assert.equal(m.langDirty(form, orig, "en"), true);
  assert.equal(m.langDirty(form, orig, "kg"), true);
});

test("время перевода", () => {
  assert.match(m.fmtWhen("2026-12-10T09:05:00Z"), /10\.12\.2026/);
  assert.equal(m.fmtWhen(""), "");
  assert.equal(m.fmtWhen("nope"), "");
});

test("перевод на другом языке — «Не тот язык»", () => {
  assert.equal(m.stateInfo("wrong").label, "Не тот язык");
  assert.equal(m.stateInfo("wrong").tone, "bad");
  assert.equal(m.needsTranslation("wrong"), true);
});

test("свежий перевод с сервера не затирается сохранением (по полям, аудит D9)", () => {
  const orig = m.langFormFrom({ title_en: "Old title", excerpt_en: "Old excerpt", content_en: "Old body", content_kg: "КГ" });
  const form = structuredClone(orig);
  form.en.title = "Edited title"; // админ правит только заголовок
  // Пока правка не сохранена, сервер перевёл английский заново.
  const fresh = m.langFormFrom({ title_en: "New title", excerpt_en: "New excerpt", content_en: "New body", content_kg: "КГ" });
  const merged = m.mergeLangForm(form, orig, fresh);
  assert.deepEqual(merged.en, { title: "Edited title", excerpt: "New excerpt", content: "New body" });
  assert.deepEqual(merged.kg, fresh.kg);
  // Сохранение отправит только заголовок — свежие анонс и текст не откатятся.
  assert.deepEqual(m.changedLangFields(merged, fresh), { title_en: "Edited title" });
  // Без правок форма просто становится свежей.
  assert.deepEqual(m.mergeLangForm(orig, orig, fresh), fresh);
});
