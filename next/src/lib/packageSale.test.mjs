// Акция на пакеты: цена на карточке = цена при оплате, отсчёт, конец акции на глазах.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/packageSale.test.mjs
import "./vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const {
  commonSale,
  countdownParts,
  nextSaleEnd,
  parseSale,
  personalPrice,
  salePriceNow,
  shownPrice,
  withSale,
} = await import("./packageSale.ts");

const T0 = 1_800_000_000_000;
// Пакет «как с сервера»: идёт акция −20% ещё час.
const onSale = withSale(
  { id: 1, price: "392.00", list_price: "490.00", sale: { percent: 20, ends_at: "x", seconds_left: 3600 } },
  T0,
);
const regular = withSale({ id: 2, price: "990.00", list_price: "990.00", sale: null }, T0);

test("акция: старая цена зачёркнута, платить — цену по акции, отсчёт от секунд сервера", () => {
  const s = shownPrice(onSale, T0 + 1000);
  assert.deepEqual(s, { list: 490, toPay: 392, via: "sale", percent: 20, saleEndsAt: T0 + 3_600_000 });
  assert.deepEqual(shownPrice(regular, T0), { list: 990, toPay: 990, via: null, percent: null, saleEndsAt: null });
});

test("акция кончилась на глазах — снова обычная цена без перезагрузки", () => {
  const s = shownPrice(onSale, T0 + 3_600_000);
  assert.equal(s.toPay, 490);
  assert.equal(s.via, null);
  assert.equal(salePriceNow(onSale, T0 + 3_600_001), 490);
});

test("личная скидка не складывается с акцией: выгоднее — та и действует, от обычной цены", () => {
  // 10% от 490 = 441 — хуже акции (392): остаётся акция.
  assert.equal(shownPrice(onSale, T0, 10).via, "sale");
  // 30% от 490 = 343 — лучше акции; не 392 × 0,7.
  assert.deepEqual(shownPrice(onSale, T0, 30), { list: 490, toPay: 343, via: "personal", percent: 30, saleEndsAt: null });
  // Без акции личная скидка — как раньше.
  assert.equal(shownPrice(regular, T0, 20).toPay, 792);
  // Равные суммы — акция (сервер личную скидку тогда не тратит).
  const half = withSale({ price: "245.00", list_price: "490.00", sale: { percent: 50, seconds_left: 60 } }, T0);
  assert.equal(shownPrice(half, T0, 50).via, "sale");
});

test("старый ответ сервера без list_price и sale — цена как есть", () => {
  assert.deepEqual(shownPrice({ price: 490 }, T0), { list: 490, toPay: 490, via: null, percent: null, saleEndsAt: null });
  assert.equal(shownPrice({ price: 490 }, T0, 20).toPay, 392);
});

test("кривые данные акции не дают скидки", () => {
  for (const raw of [null, "x", { percent: 0, seconds_left: 10 }, { percent: 20, seconds_left: 0 },
    { percent: 120, seconds_left: 10 }, { percent: "abc", seconds_left: 10 }]) {
    assert.equal(parseSale(raw, T0), null, JSON.stringify(raw));
  }
  // Цена «по акции» не ниже обычной — это не акция.
  const odd = withSale({ price: "490.00", list_price: "490.00", sale: { percent: 20, seconds_left: 60 } }, T0);
  assert.equal(shownPrice(odd, T0).via, null);
  assert.equal(personalPrice(490, 20), 392);
});

test("ближайший конец акции и общая акция над карточками", () => {
  const later = withSale({ price: "792.00", list_price: "990.00", sale: { percent: 20, seconds_left: 3630 } }, T0);
  assert.equal(nextSaleEnd([onSale, regular, later], T0), T0 + 3_600_000);
  assert.equal(nextSaleEnd([regular], T0), null);
  assert.deepEqual(commonSale([onSale, later], T0), { percent: 20, endsAt: T0 + 3_600_000, all: true });
  assert.deepEqual(commonSale([onSale, regular], T0), { percent: 20, endsAt: T0 + 3_600_000, all: false });
  assert.equal(commonSale([regular], T0), null);
  assert.equal(commonSale([onSale], T0 + 3_600_000), null);
});

test("отсчёт: дни отдельно, часы-минуты-секунды двумя цифрами", () => {
  assert.deepEqual(countdownParts(93_784_000), { days: 1, clock: "02:03:04" });
  assert.deepEqual(countdownParts(59_999), { days: 0, clock: "00:00:59" });
  assert.deepEqual(countdownParts(-5), { days: 0, clock: "00:00:00" });
});
