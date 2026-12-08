// Отказ Cloudflare не доходит до человека своим английским текстом (08.12.2026).
// Запуск: node --experimental-strip-types --test src/tools/edgeError.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";

const E = await import("./edgeError.ts");

const CF_502 = {
  type: "https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-502/",
  title: "Error 502: Bad gateway",
  status: 502,
  detail: "The origin web server returned an invalid or incomplete response to Cloudflare.",
  error_code: 502,
  cloudflare_error: true,
};

test("JSON Cloudflare узнаётся по cloudflare_error и по type", () => {
  assert.equal(E.isEdgeError(CF_502), true);
  const { cloudflare_error, ...withoutFlag } = CF_502;
  void cloudflare_error;
  assert.equal(E.isEdgeError(withoutFlag), true);
});

test("наши отказы не трогаем", () => {
  for (const ours of [
    { detail: "Не получилось придумать реплики — попробуйте ещё раз", error_code: "plan_failed" },
    { error: "x", type: "price_changed" },
    { type: "https://evil.example/cloudflare.com.fake" },
    null,
    "строка",
    [1, 2],
  ]) {
    assert.equal(E.isEdgeError(ours), false, JSON.stringify(ours));
  }
});

test("stripEdgeError: вместо текста Cloudflare — пометка без detail", () => {
  const out = E.stripEdgeError(CF_502, 502);
  assert.deepEqual(out, { edge_error: true, status: 502 });
  assert.equal("detail" in out, false);
  const ours = { detail: "Своя ошибка" };
  assert.equal(E.stripEdgeError(ours, 503), ours);
});

test("originStatus: 503 с X-Origin-Status возвращается к 502/504, остальное — как есть", () => {
  const h = (v) => new Headers(v == null ? {} : { "X-Origin-Status": v });
  assert.equal(E.originStatus(503, h("502")), 502);
  assert.equal(E.originStatus(503, h("504")), 504);
  assert.equal(E.originStatus(503, h(null)), 503);
  assert.equal(E.originStatus(503, h("500")), 503);
  assert.equal(E.originStatus(503, h("junk")), 503);
  assert.equal(E.originStatus(502, h("504")), 502);
  assert.equal(E.originStatus(200, h("502")), 200);
  assert.equal(E.originStatus(503, null), 503);
});
