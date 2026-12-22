// Герой и сцена переживают вход и оплату (components/studio/studioReturn.ts).
// Запуск: node --experimental-strip-types --test src/components/studio/studioReturn.test.mjs
import { afterEach, test } from "node:test";
import assert from "node:assert/strict";
import {
  forgetStudioReturn,
  parseStudioReturn,
  readStudioReturn,
  rememberStudioReturn,
  sceneFirst,
} from "./studioReturn.ts";

const NOW = 1_800_000_000_000;
const DAY = 24 * 3600 * 1000;

function browser(storage) {
  globalThis.window = { localStorage: storage };
}

function memory() {
  const box = new Map();
  return {
    getItem: (k) => box.get(k) ?? null,
    setItem: (k, v) => void box.set(k, String(v)),
    removeItem: (k) => void box.delete(k),
  };
}

afterEach(() => {
  delete globalThis.window;
});

test("запомнили — вернули тех же героя и сцену", () => {
  browser(memory());
  rememberStudioReturn(7, 42);
  assert.deepEqual(readStudioReturn(), { hero: 7, scene: 42 });
  // Последний шаг главнее: после примерки выбрали другого героя.
  rememberStudioReturn(9);
  assert.deepEqual(readStudioReturn(), { hero: 9, scene: null });
  forgetStudioReturn();
  assert.equal(readStudioReturn(), null);
});

test("начали новый мультфильм — помним и это, даже без героя", () => {
  browser(memory());
  rememberStudioReturn(7, 42, true);
  assert.deepEqual(readStudioReturn(), { hero: 7, scene: 42, fresh: true });
  rememberStudioReturn(null, null, true);
  assert.deepEqual(readStudioReturn(), { hero: null, scene: null, fresh: true });
  // Мультфильм открыт — отметки нет, студия откроет его же.
  rememberStudioReturn(7, 42, false);
  assert.deepEqual(readStudioReturn(), { hero: 7, scene: 42 });
});

test("запоминать нечего — старая запись не остаётся", () => {
  browser(memory());
  rememberStudioReturn(7, 42);
  rememberStudioReturn(null, null);
  assert.equal(readStudioReturn(), null);
});

test("устаревшая и испорченная записи не мешают открыть студию", () => {
  const saved = (over) => JSON.stringify({ hero: 7, scene: 42, at: NOW, ...over });
  assert.deepEqual(parseStudioReturn(saved({ at: NOW - DAY + 1 }), NOW), { hero: 7, scene: 42 });
  assert.deepEqual(parseStudioReturn(saved({ scene: "нет" }), NOW), { hero: 7, scene: null });
  for (const [why, raw] of [
    ["прошли сутки", saved({ at: NOW - DAY })],
    ["часы увели далеко вперёд", saved({ at: NOW + DAY })],
    ["нет времени", saved({ at: undefined })],
    ["нет ни героя, ни сцены", saved({ hero: 0, scene: -3 })],
    ["не JSON", "{"],
    ["null", "null"],
    ["нет записи", null],
  ]) assert.equal(parseStudioReturn(raw, NOW), null, why);
});

test("браузер без хранилища ничего не ломает", () => {
  const no = () => {
    throw new Error("SecurityError");
  };
  browser({ getItem: no, setItem: no, removeItem: no });
  rememberStudioReturn(7, 42);
  forgetStudioReturn();
  assert.equal(readStudioReturn(), null);
});

test("сцена, на которой остановились, стоит первой и не повторяется", () => {
  const all = [1, 2, 3, 4, 5].map((id) => ({ id }));
  const ids = (list) => list.map((p) => p.id);
  assert.deepEqual(ids(sceneFirst(all, all, 4)), [4, 1, 2, 3, 5]);
  // В показанном списке её нет (другая подборка) — всё равно покажем.
  assert.deepEqual(ids(sceneFirst(all.slice(0, 2), all, 4)), [4, 1, 2]);
  assert.equal(sceneFirst(all, all, null), all);
  assert.equal(sceneFirst(all, all, 99), all);
});
