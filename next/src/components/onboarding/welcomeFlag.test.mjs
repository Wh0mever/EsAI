// Приветственное окно: показывается один раз и только свежему пользователю (ТЗ 05.12.2026).
// Запуск: node --experimental-strip-types --test src/components/onboarding/welcomeFlag.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";

const W = await import("./welcomeFlag.ts");
const NOW = 1_800_000_000_000;

test("welcomeDue: свежая метка — показать, старше трёх дней — нет", () => {
  assert.equal(W.welcomeDue(String(NOW - 60_000), NOW), true);
  assert.equal(W.welcomeDue(String(NOW - W.WELCOME_MAX_AGE_MS + 1000), NOW), true);
  assert.equal(W.welcomeDue(String(NOW - W.WELCOME_MAX_AGE_MS - 1), NOW), false);
});

test("welcomeDue: старый формат «1» понимаем, мусор и будущее — нет", () => {
  assert.equal(W.welcomeDue("1", NOW), true);
  for (const bad of [null, "", "0", "abc", "12", String(NOW + 10 * 60_000), "1e12"]) {
    assert.equal(W.welcomeDue(bad, NOW), false, String(bad));
  }
  assert.equal(W.welcomeDue(String(NOW + 30_000), NOW), true, "часы чуть впереди — ещё можно");
});

test("markWelcome → readWelcome → clearWelcome на заглушке localStorage", () => {
  const store = new Map();
  globalThis.window = {
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
  };
  try {
    assert.equal(W.readWelcome(NOW), "none");
    W.markWelcome(NOW);
    assert.equal(store.get(W.WELCOME_FLAG), String(NOW));
    assert.equal(W.readWelcome(NOW + 1000), "show");
    assert.equal(W.readWelcome(NOW + W.WELCOME_MAX_AGE_MS + 1), "stale");
    W.clearWelcome();
    assert.equal(W.readWelcome(NOW), "none");
  } finally {
    delete globalThis.window;
  }
});
