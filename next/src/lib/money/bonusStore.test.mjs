// Размеры бонусов из админки: вернувшийся посетитель обязан получить новое число.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/money/bonusStore.test.mjs
import "../vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { BONUS_LS_KEY, createBonusStore, parseBonus } = await import("./bonusStore.ts");

const bonus = (daily, welcome = 0) => ({ welcome_bonus: welcome, daily_free_credits: daily });

/** Память браузера: saved — то, что осталось с прошлого визита. */
function browser(saved) {
  const data = new Map(saved === undefined ? [] : [[BONUS_LS_KEY, saved]]);
  return { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, v), data };
}

test("прошлый визит показываем сразу, но сервер всё равно спрашиваем (22.12.2026: норма 1 → 5)", async () => {
  const memory = browser(JSON.stringify(bonus(1)));
  let asked = 0;
  const store = createBonusStore(async () => (asked++, bonus(5)), () => memory);
  assert.deepEqual(store.snapshot(), bonus(1));
  await store.refresh();
  assert.equal(asked, 1, "число из памяти — не ответ сервера");
  assert.deepEqual(store.snapshot(), bonus(5));
  assert.deepEqual(JSON.parse(memory.data.get(BONUS_LS_KEY)), bonus(5), "следующий визит начнёт с нового числа");
});

test("один запрос на страницу, и новое число видят все, кто на ней показан", async () => {
  let asked = 0;
  const store = createBonusStore(async () => (asked++, bonus(5)), () => browser());
  const seen = [];
  store.subscribe(() => seen.push(["меню", store.snapshot()]));
  store.subscribe(() => seen.push(["окно", store.snapshot()]));
  store.subscribe(() => seen.push(["закрыто", null]))();
  await Promise.all([store.refresh(), store.refresh(), store.refresh()]);
  await store.refresh();
  assert.equal(asked, 1);
  assert.deepEqual(seen, [["меню", bonus(5)], ["окно", bonus(5)]]);
});

test("сбой: остаётся число прошлого визита, следующий вызов пробует снова", async () => {
  const answers = [
    () => Promise.reject(new Error("нет сети")),
    () => { throw new Error("упало сразу"); },
    async () => null,
    async () => bonus(5),
  ];
  const store = createBonusStore(() => answers.shift()(), () => browser(JSON.stringify(bonus(3))));
  for (const left of [3, 2, 1]) {
    await store.refresh();
    assert.equal(answers.length, left);
    assert.deepEqual(store.snapshot(), bonus(3));
  }
  await store.refresh();
  assert.deepEqual(store.snapshot(), bonus(5));
});

test("снимок не меняется сам по себе — иначе React рисует по кругу", async () => {
  const store = createBonusStore(async () => bonus(5), () => browser(JSON.stringify(bonus(1))));
  assert.equal(store.snapshot(), store.snapshot());
  await store.refresh();
  assert.equal(store.snapshot(), store.snapshot());
});

test("память браузера под запретом или испорчена — работаем без неё", async () => {
  const closed = createBonusStore(async () => bonus(5), () => { throw new Error("SecurityError"); });
  assert.equal(closed.snapshot(), null);
  await closed.refresh();
  assert.deepEqual(closed.snapshot(), bonus(5));
  for (const saved of ["", "{", "null", "7", '{"daily_free_credits":5}', '{"welcome_bonus":"x","daily_free_credits":5}']) {
    assert.equal(createBonusStore(async () => null, () => browser(saved)).snapshot(), null, saved);
  }
  assert.equal(createBonusStore(async () => null, () => null).snapshot(), null, "памяти браузера нет");
});

test("parseBonus: ноль — настоящее число (бонус выключен), а не «неизвестно»", () => {
  assert.deepEqual(parseBonus(bonus(0)), bonus(0));
  assert.deepEqual(parseBonus({ ...bonus(5), extra: 1 }), bonus(5));
  assert.equal(parseBonus(undefined), null);
});

test("useBonusSettings спрашивает сервер при каждой загрузке, а не только когда память браузера пуста", () => {
  const hook = readFileSync(new URL("../../hooks/useBonusSettings.ts", import.meta.url), "utf8");
  assert.match(hook, /fetchData\("plans\/bonus-settings\/", "GET"/);
  assert.match(hook, /return res\?\.ok \? res\.data : null;/);
  assert.match(hook, /useSyncExternalStore\(store\.subscribe, store\.snapshot, unknown\)/);
  assert.match(hook, /useEffect\(\(\) => \{\s+void store\.refresh\(\);\s+\}, \[retryOn\]\);/);
});
