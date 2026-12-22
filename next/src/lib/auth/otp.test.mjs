// Вход по коду с почты: разбор введённого, память страницы и слова на ответы сервера.
// Запуск: node --experimental-strip-types --test src/lib/auth/otp.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  CODE_TTL_MS,
  afterConfirm,
  afterRequest,
  cleanCode,
  cleanEmail,
  clock,
  loadSentCode,
  parseSentCode,
  secondsLeft,
  sentCodeAfter,
} from "./otp.ts";

const NOW = 1_800_000_000_000;

test("почта: то, что добавила клавиатура телефона, убираем сами", () => {
  for (const raw of ["name@gmail.com", " Name@Gmail.com ", "name @gmail.com", "name@gmail.com. ", "name@gmail.com\u200b", "name@gmail.com,"]) {
    assert.equal(cleanEmail(raw), "name@gmail.com", JSON.stringify(raw));
  }
  assert.equal(cleanEmail("a.b+c@mail.edu.kg"), "a.b+c@mail.edu.kg");
});

test("почта: опечатку видно до отправки", () => {
  const bad = [
    "", "   ", "name", "gmail.com", "name@", "@gmail.com", "name@gmail", "name@gmail,com", "name@gmail..com",
    "name@.com", "a@b@gmail.com", "name@gmail.c", "name@gmail.сom" /* русская «с» */, "имя@gmail.com",
    "name<name@gmail.com>", "name@gmail.xn--om-nmc" /* та же русская «с», но уже из Chrome */, null, undefined, 42,
  ];
  for (const raw of bad) assert.equal(cleanEmail(raw), null, JSON.stringify(raw));
});

test("код: цифры, вставленное письмо и тема письма на трёх языках", () => {
  const same = [
    "482913", " 482913 ", "482 913", "482-913", "482\u2013913",
    "482913 — код входа в EsAI", "482913 is your EsAI sign-in code", "482913 — EsAI'ге кирүү коду",
    "Ваш код для входа в EsAI: 482913\n\nКод действует 10 минут.", "10:05 482913", "Код: 482 913",
  ];
  for (const raw of same) assert.equal(cleanCode(raw), "482913", JSON.stringify(raw));
  // Код тестового входа длиннее шести цифр — не обрезаем.
  assert.equal(cleanCode("1234567890"), "1234567890");
  assert.equal(cleanCode("12a"), "12");
  for (const raw of ["", "abc", null, undefined]) assert.equal(cleanCode(raw), "", JSON.stringify(raw));
});

test("в файле нет записи, на которой падают iPhone до iOS 16.4", () => {
  const source = readFileSync(new URL("./otp.ts", import.meta.url), "utf8").replace(/^\s*\/\/.*$/gm, "");
  assert.ok(!/\(\?<[!=]/.test(source));
});

test("память: помним отправленный код, пока он живёт", () => {
  const saved = (over = {}) => JSON.stringify({ email: "name@gmail.com", sentAt: NOW - 1000, retryAt: NOW + 59_000, ...over });
  assert.deepEqual(parseSentCode(saved(), NOW), { email: "name@gmail.com", sentAt: NOW - 1000, retryAt: NOW + 59_000 });
  assert.ok(parseSentCode(saved({ sentAt: NOW - CODE_TTL_MS + 1 }), NOW));
  for (const [why, raw] of [
    ["срок вышел", saved({ sentAt: NOW - CODE_TTL_MS })],
    ["часы перевели назад", saved({ sentAt: NOW + 5000 })],
    ["нет времени", saved({ sentAt: undefined })],
    ["нет почты", saved({ email: "" })],
    ["не JSON", "{"],
    ["null", "null"],
    ["пусто", ""],
    ["нет записи", null],
  ]) assert.equal(parseSentCode(raw, NOW), null, why);
  // Без браузерного хранилища страница просто начинает с ввода почты.
  assert.equal(loadSentCode(NOW), null);
});

test("отсчёт до нового письма", () => {
  assert.equal(secondsLeft(NOW + 60_000, NOW), 60);
  assert.equal(secondsLeft(NOW + 59_001, NOW), 60);
  assert.equal(secondsLeft(NOW + 1, NOW), 1);
  assert.equal(secondsLeft(NOW, NOW), 0);
  assert.equal(secondsLeft(NOW - 5000, NOW), 0);
  // Перевели часы на три часа назад — кнопка не запирается на три часа.
  assert.equal(secondsLeft(NOW + 3 * 3600_000, NOW), 0);
  assert.equal(secondsLeft(NaN, NOW), 0);
  assert.equal(clock(60), "1:00");
  assert.equal(clock(59), "0:59");
  assert.equal(clock(5), "0:05");
});

test("письмо ушло: поле для кода и отсчёт по словам сервера", () => {
  const reply = { status: 200, data: { status: "success", message: "…", retry_after: 45, expires_in: 600 } };
  assert.deepEqual(afterRequest(reply, "request"), { step: "verify", key: null, tone: "info", sent: true, retryAfter: 45, expiresIn: 600 });
  assert.equal(afterRequest(reply, "verify").key, "auth.resent");
  // Сервер прежней версии чисел не шлёт — ждём минуту.
  assert.equal(afterRequest({ status: 200, data: { status: "success" } }, "request").retryAfter, 60);
});

test("код уже просили — открываем поле для него, а не отказываем", () => {
  const cooldown = (more) => afterRequest({ status: 429, data: { status: "error", error_code: "cooldown", ...more } }, "request");
  const v = { step: "verify", key: "auth.code_already", tone: "info", sent: true };
  assert.deepEqual(cooldown({ retry_after: 12, expires_in: 552 }), { ...v, retryAfter: 12, expiresIn: 552 });
  // Пауза растёт до десяти минут — страница ей верит.
  assert.deepEqual(cooldown({ retry_after: 600, expires_in: 600 }), { ...v, retryAfter: 600, expiresIn: 600 });
  // Письмо ещё уходит, сервер возраста не знает; прошлая версия сервера его не присылала.
  assert.deepEqual(cooldown({ retry_after: 60, expires_in: 0 }), { ...v, retryAfter: 60, expiresIn: 600 });
  assert.deepEqual(cooldown({ retry_after: 60 }), { ...v, retryAfter: 60, expiresIn: 600 });
});

test("почта отказала: поле для кода открыто, только если прошлый код ещё работает", () => {
  const limit = (code_alive) => ({ status: 502, data: { status: "error", error_code: "mail_limit", code_alive } });
  assert.deepEqual(
    [afterRequest(limit(true), "request").step, afterRequest(limit(true), "request").key],
    ["verify", "auth.mail_limit_code_alive"],
  );
  assert.deepEqual(
    [afterRequest(limit(false), "request").step, afterRequest(limit(false), "request").key],
    ["request", "status_extended.mail_limit"],
  );
  // С шага кода при отказе почты не выгоняем: человек увидит, как войти иначе.
  assert.equal(afterRequest(limit(false), "verify").step, "verify");
  const failed = (code_alive) => ({ status: 502, data: { error_code: "mail_failed", code_alive } });
  assert.equal(afterRequest(failed(true), "request").key, "auth.mail_failed_code_alive");
  assert.deepEqual([afterRequest(failed(false), "request").step, afterRequest(failed(false), "request").key], ["request", "auth.mail_failed"]);
});

test("что помнит страница после ответа", () => {
  const retryAt = NOW + 60_000;
  const sent = (expiresIn) => ({ step: "verify", key: null, tone: "info", sent: true, retryAfter: 60, expiresIn });
  assert.deepEqual(sentCodeAfter("a@b.kg", sent(600), null, NOW, retryAt), { email: "a@b.kg", sentAt: NOW, retryAt });
  // «Код уже отправлен», коду осталось 500 секунд — значит, письму 100: дольше его и не помним.
  assert.equal(sentCodeAfter("a@b.kg", sent(500), null, NOW, retryAt).sentAt, NOW - 100_000);
  assert.equal(sentCodeAfter("a@b.kg", sent(undefined), null, NOW, retryAt).sentAt, NOW);
  // Почта отказала, но прошлый код работает: возраст у него прежний.
  const alive = { step: "verify", key: "auth.mail_limit_code_alive", tone: "error", retryAfter: 60 };
  const known = { email: "a@b.kg", sentAt: NOW - 300_000, retryAt: 0 };
  assert.equal(sentCodeAfter("a@b.kg", alive, known, NOW, retryAt).sentAt, NOW - 300_000);
  assert.equal(sentCodeAfter("c@d.kg", alive, known, NOW, retryAt).sentAt, NOW);
  assert.equal(sentCodeAfter("a@b.kg", alive, null, NOW, retryAt).sentAt, NOW);
});

test("отказы запроса кода", () => {
  const at = (status, data, step = "verify") => {
    const v = afterRequest({ status, data }, step);
    return [v.step, v.key, Boolean(v.invalid)];
  };
  // Адрес не тот или закрыт — обратно к почте, даже если просили с шага кода.
  assert.deepEqual(at(400, { error_code: "bad_email" }), ["request", "auth.email_bad", true]);
  assert.deepEqual(at(403, { error_code: "blocked" }), ["request", "auth.blocked", false]);
  assert.deepEqual(at(429, { detail: "Request was throttled." }), ["verify", "auth.too_fast", false]);
  assert.deepEqual(at(0, null), ["verify", "auth.offline", false]);
  assert.deepEqual(at(503, { edge_error: true, status: 502 }, "request"), ["request", "auth.mail_failed", false]);
  assert.deepEqual(at(500, "<html>", "request"), ["request", "auth.mail_failed", false]);
});

test("код не подошёл: каждый случай — своими словами", () => {
  const at = (status, data) => afterConfirm({ status, data });
  assert.equal(at(400, { error_code: "wrong_code", attempts_left: 4 }).key, "auth.code_wrong");
  assert.deepEqual(at(400, { error_code: "wrong_code", attempts_left: 2 }).values, { left: 2 });
  assert.equal(at(400, { error_code: "wrong_code", attempts_left: 1 }).key, "auth.code_wrong_left");
  assert.equal(at(400, { error_code: "wrong_code" }).key, "auth.code_wrong");
  for (const [error_code, key] of [["code_expired", "auth.code_expired"], ["too_many", "auth.code_too_many"]]) {
    const v = at(400, { error_code });
    assert.deepEqual([v.key, v.dead, "retryAfter" in v], [key, true, false], error_code);
    // Новый код можно просить раньше, чем шёл отсчёт; 0 — уже сейчас.
    for (const wait of [40, 0]) assert.equal(at(429, { error_code, retry_after: wait }).retryAfter, wait);
    for (const odd of [-5, 601, "x", null]) assert.equal("retryAfter" in at(429, { error_code, retry_after: odd }), false, String(odd));
  }
  assert.deepEqual(at(429, { error_code: "pause", retry_after: 61 }).values, { minutes: 2 });
  assert.deepEqual(at(429, { error_code: "pause" }).values, { minutes: 1 });
  assert.equal(at(429, { error_code: "day_limit" }).key, "auth.code_day_limit");
  assert.equal(at(403, { error_code: "blocked" }).key, "auth.blocked");
  assert.equal(at(429, { detail: "Request was throttled." }).key, "auth.too_fast");
  assert.equal(at(0, null).key, "auth.offline");
  assert.equal(at(409, { error: "Не удалось войти." }).key, "auth.login_failed");
  assert.equal(at(500, "<html>").key, "auth.login_failed");
  // Со шага кода отказ никого не уводит.
  for (const d of [{ error_code: "wrong_code" }, { error_code: "blocked" }, null]) assert.equal(at(400, d).step, "verify");
});

test("для каждого ответа есть перевод на трёх языках", () => {
  const source = readFileSync(new URL("./otp.ts", import.meta.url), "utf8");
  const keys = [...new Set([...source.matchAll(/"((?:auth|status_extended)\.[a-z_]+)"/g)].map((m) => m[1]))];
  assert.ok(keys.length >= 16, `ключей найдено ${keys.length}`);
  for (const lang of ["ru", "en", "kg"]) {
    const dict = JSON.parse(readFileSync(new URL(`../../locales/${lang}/common.json`, import.meta.url), "utf8"));
    for (const key of keys) {
      const [group, name] = key.split(".");
      assert.equal(typeof dict[group]?.[name], "string", `${lang}: ${key}`);
    }
  }
});
