// Загрузка статьи для страницы /blog/[slug] (lib/content.ts): повтор при временном сбое
// API и разница между «статьи нет» (404) и «API не ответил» (исключение → 500).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/blog/contentFetch.test.mjs
import "../vstudio/nodeTsHooks.mjs";
import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";

const c = await import("../content.ts");

const ARTICLE = { slug: "flux-3-image-klein", title_ru: "FLUX 3", content_ru: "# FLUX" };
const realFetch = globalThis.fetch;
let calls;

function json(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function script(...answers) {
  calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    const next = answers.shift();
    if (next instanceof Error) throw next;
    return typeof next === "function" ? next() : next;
  };
}

beforeEach(() => { calls = []; });
afterEach(() => { globalThis.fetch = realFetch; });

test("статья с первого раза — один запрос, без signal (Next склеит его с запросом метаданных)", async () => {
  script(json(200, ARTICLE));
  const a = await c.loadArticle("flux-3-image-klein");
  assert.equal(a.slug, "flux-3-image-klein");
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/api\/content\/articles\/flux-3-image-klein\/$/);
  assert.equal(calls[0].init.signal, undefined);
  assert.equal(calls[0].init.next.revalidate, 300);
});

test("429 от лимита — повтор, статья на месте", async () => {
  script(json(429, { detail: "Request was throttled." }), json(200, ARTICLE));
  const a = await c.loadArticle("flux-3-image-klein");
  assert.equal(a.slug, "flux-3-image-klein");
  assert.equal(calls.length, 2);
  // повтор с signal: иначе Next вернул бы склеенный неудачный ответ
  assert.ok(calls[1].init.signal instanceof AbortSignal);
});

test("обрыв сети и страница ошибки прокси вместо JSON — тоже повтор", async () => {
  script(new TypeError("fetch failed"), json(200, ARTICLE));
  assert.equal((await c.loadArticle("x")).slug, "flux-3-image-klein");
  script(() => new Response("<html>Bad gateway</html>", { status: 200, headers: { "content-type": "text/html" } }), json(200, ARTICLE));
  assert.equal((await c.loadArticle("x")).slug, "flux-3-image-klein");
});

test("404 — статьи нет: null без повтора", async () => {
  script(json(404, { detail: "Not found." }));
  assert.equal(await c.loadArticle("net-takoy"), null);
  assert.equal(calls.length, 1);
});

test("сбой дважды подряд — исключение, а не ложный 404", async () => {
  script(json(503, {}), json(429, {}));
  await assert.rejects(c.loadArticle("flux-3-image-klein"), (e) => {
    assert.ok(e instanceof c.ArticleUnavailableError);
    assert.match(e.message, /429/);
    return true;
  });
  assert.equal(calls.length, 2);
});

test("403 и прочие отказы не повторяются, но и за 404 не выдаются", async () => {
  script(json(403, {}));
  await assert.rejects(c.loadArticle("flux-3-image-klein"), c.ArticleUnavailableError);
  assert.equal(calls.length, 1);
});

test("список статей и старый getArticle по-прежнему не бросают: при сбое — пусто", async () => {
  script(json(429, {}), json(429, {}));
  assert.deepEqual(await c.getArticles(), []);
  script(json(502, {}), json(200, [ARTICLE]));
  assert.equal((await c.getArticles()).length, 1);
  script(json(500, {}), json(500, {}));
  assert.equal(await c.getArticle("flux-3-image-klein"), null);
  script(json(200, { data: ARTICLE }));
  assert.equal((await c.getArticle("flux-3-image-klein")).slug, "flux-3-image-klein");
});

test("пустой slug — null без запроса", async () => {
  script();
  assert.equal(await c.loadArticle(""), null);
  assert.equal(calls.length, 0);
});
