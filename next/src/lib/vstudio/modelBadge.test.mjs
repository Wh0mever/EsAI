import "./nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { modelBadgeText } = await import("./modelBadge.ts");
const load = (l) => JSON.parse(readFileSync(new URL(`../../locales/${l}/vstudio.json`, import.meta.url), "utf8"));
const tr = (dict) => (key, o) => key.split(".").reduce((d, k) => d?.[k], dict) ?? o.defaultValue;

const PROD = ["Редактирование", "Быстрая генерация", "Максимальное качество", "Универсальная модель", "Для соцсетей",
  "Длинные ролики", "Лучший баланс"];

test("метки, которые стоят на сайте, переведены на оба языка", () => {
  for (const lang of ["en", "kg"]) {
    const t = tr(load(lang));
    for (const badge of PROD) assert.notEqual(modelBadgeText(t, badge), badge, `${lang}: ${badge}`);
  }
  for (const badge of PROD) assert.equal(modelBadgeText(tr(load("ru")), badge), badge);
});

test("своя метка из админки остаётся как написана", () => {
  assert.equal(modelBadgeText(tr(load("en")), " Новинка "), "Новинка");
  assert.equal(modelBadgeText(tr(load("en")), null), "");
});
