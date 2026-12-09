// Админка, «Подписки»: разбор ответа, черновик тарифа, проверка полей, превью экономики (subscriptionsAdmin.ts).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/app/admin-new/subscriptions/subscriptionsAdmin.test.mjs
import "../../../lib/vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const sa = await import("./subscriptionsAdmin.ts");

// Ответ GET manage/subscriptions/ в форме views_manage.SubscriptionsManageView.
const PLAN = {
  id: 2,
  code: "plus",
  name: "Плюс",
  name_en: "Plus",
  name_kg: "",
  description: "Для регулярной работы",
  description_en: "",
  description_kg: "",
  weekly_credits: 350,
  price_month: "990.00",
  price_year: "9990.00",
  currency: "KGS",
  is_active: true,
  featured: true,
  sort_order: 20,
  subscribers: 3,
};
const ASSUMPTIONS = {
  markup_pct: "35",
  credit_kgs: "0.8000",
  kgs_per_usd: "87.45",
  openrouter_fee_pct: "5.5",
  fee_pct: "5.0",
  cost_per_credit_kgs: "0.6252",
};
const MONTH = {
  period: "month",
  price: "990.00",
  price_per_month: "990.00",
  credits: 1500,
  price_per_credit: "0.6600",
  vs_packages_pct: "17.5",
  cost_at_full_use: "937.80",
  net_revenue: "940.50",
  profit_at_full_use: "2.70",
  margin_at_full_use_pct: "0.3",
  safe_markup_pct: 35,
  thin_models: [{ id: 7, name: "Nano Banana", markup_pct: "10", margin_pct: "-21.3" }],
};
const OVERVIEW = {
  mode: "staff",
  settings_mode: "off",
  can_edit: true,
  fee_pct: "5",
  plans: [PLAN, { id: 0, name: "битый" }, { id: 3, name: "" }],
  economics: { available: true, assumptions: ASSUMPTIONS, plans: { 2: { month: MONTH, year: null } } },
  examples: [
    { kind: "video", model: "Seedance 2.0", resolution: "720p", seconds: 5, credits: 35 },
    { kind: "image", model: "Nano Banana", resolution: "", seconds: 0, credits: 4 },
    { kind: "music", model: "x", credits: 3 },
  ],
  stats: { live: 3, charges_30d: 4, revenue_30d: "3960.00" },
  recent: [
    {
      id: 10,
      user_id: 5,
      email: "a@b.kg",
      plan: "Плюс",
      period: "month",
      weekly_credits: 350,
      price: "990.00",
      status: "active",
      starts_at: "2026-12-01T00:00:00+00:00",
      ends_at: "2026-12-31T00:00:00+00:00",
      live: true,
    },
    { id: 11, period: "week" },
  ],
};

test("разбор ответа: битые строки отброшены, экономика по id тарифа, неизвестный вид примера пропущен", () => {
  const o = sa.parseOverview(OVERVIEW);
  assert.ok(o);
  assert.equal(o.mode, "staff");
  assert.equal(o.settingsMode, "off");
  assert.equal(o.canEdit, true);
  assert.equal(sa.parseOverview({ ...OVERVIEW, can_edit: undefined }).canEdit, null);
  assert.equal(o.plans.length, 1);
  assert.equal(o.plans[0].nameEn, "Plus");
  assert.equal(o.plans[0].priceYear, "9990.00");
  assert.equal(o.plans[0].subscribers, 3);
  assert.equal(o.economics.available, true);
  const econ = o.economics.plans[2];
  assert.equal(econ.month.credits, 1500);
  assert.equal(econ.month.safeMarkupPct, 35);
  assert.equal(econ.month.thinModels[0].marginPct, "-21.3");
  assert.equal(econ.year, undefined);
  assert.equal(o.units.length, 2);
  assert.equal(o.stats.revenue30d, "3960.00");
  assert.equal(o.recent.length, 1);
});

test("разбор ответа: без режима или списка тарифов — null; экономики нет — available:false", () => {
  assert.equal(sa.parseOverview(null), null);
  assert.equal(sa.parseOverview({ ...OVERVIEW, mode: "maybe" }), null);
  assert.equal(sa.parseOverview({ ...OVERVIEW, plans: undefined }), null);
  const o = sa.parseOverview({ ...OVERVIEW, economics: { available: false } });
  assert.deepEqual(o.economics, { available: false });
  assert.deepEqual(sa.parseSettings({ mode: "on", fee_pct: "4.5" }), { mode: "on", feePct: "4.5" });
  assert.equal(sa.parseSettings({ mode: "on" }), null);
});

test("отказ из-за роли — словами раздела; ошибки полей — для подсветки", () => {
  const refusal = { status: 403, data: { detail: "x", code: "superuser_required" } };
  assert.equal(sa.isSuperuserRefusal(refusal), true);
  assert.equal(sa.errorText(refusal, "Не сохранилось"), sa.SUPERUSER_TEXT);
  const bad = { status: 400, data: { detail: "Проверьте поля.", errors: { code: "Такой код уже есть." } } };
  assert.equal(sa.errorText(bad, "Не сохранилось"), "Проверьте поля. Такой код уже есть.");
  assert.deepEqual(sa.fieldErrors(bad.data), { code: "Такой код уже есть." });
  assert.deepEqual(sa.fieldErrors("oops"), {});
});

test("черновик: цена без нулевых копеек, новый тариф выключен", () => {
  const plan = sa.parseOverview(OVERVIEW).plans[0];
  const d = sa.draftOf(plan);
  assert.equal(d.price_month, "990");
  assert.equal(d.weekly_credits, "350");
  const fresh = sa.draftOf(null, 50);
  assert.equal(fresh.is_active, false);
  assert.equal(fresh.sort_order, "50");
  assert.equal(sa.draftOf({ ...plan, priceMonth: "990.50" }).price_month, "990.50");
});

test("проверка полей — как у сервера", () => {
  const plan = sa.parseOverview(OVERVIEW).plans[0];
  assert.deepEqual(sa.validateDraft(sa.draftOf(plan)), {});
  const bad = sa.validateDraft({
    ...sa.draftOf(null),
    name: " ",
    code: "Плюс",
    weekly_credits: "1.5",
    price_month: "0",
    price_year: "abc",
    sort_order: "x",
  });
  assert.deepEqual(Object.keys(bad).sort(), ["code", "name", "price_month", "price_year", "sort_order", "weekly_credits"]);
  // Продаётся без цен — нельзя; выключенный без цен — можно.
  const noPrice = { ...sa.draftOf(plan), price_month: "", price_year: "" };
  assert.ok(sa.validateDraft(noPrice).price_month);
  assert.deepEqual(sa.validateDraft({ ...noPrice, is_active: false }), {});
  // Код занят другим тарифом.
  assert.equal(sa.validateDraft({ ...sa.draftOf(plan), code: "pro" }, ["pro"]).code, "Такой код уже есть.");
  // Пробелы и запятая в цене допустимы.
  assert.deepEqual(sa.validateDraft({ ...sa.draftOf(plan), price_year: "9 990,50" }), {});
});

test("тело запроса: новый — все поля, правка — только изменённые", () => {
  const plan = sa.parseOverview(OVERVIEW).plans[0];
  assert.deepEqual(sa.draftBody(sa.draftOf(plan), plan), {});
  const edited = { ...sa.draftOf(plan), price_year: "9 490", featured: false, code: " PLUS " };
  assert.deepEqual(sa.draftBody(edited, plan), { price_year: "9490.00", featured: false });
  assert.deepEqual(sa.draftBody({ ...sa.draftOf(plan), price_year: "" }, plan), { price_year: null });
  const created = sa.draftBody({ ...sa.draftOf(null, 5), name: "Старт", code: "start", weekly_credits: "168", price_month: "490" }, null);
  assert.equal(created.weekly_credits, 168);
  assert.equal(created.price_month, "490.00");
  assert.equal(created.price_year, null);
  assert.equal(created.sort_order, 5);
  assert.equal(created.is_active, false);
});

test("норма за период — как credits_per_days на сервере", () => {
  assert.equal(sa.creditsPerDays(350, 30), 1500);
  assert.equal(sa.creditsPerDays(350, 365), 18250);
  assert.equal(sa.creditsPerDays(168, 30), 720);
  assert.equal(sa.creditsPerDays(100, 30), 429); // 4 недели + ceil(100·2/7)
});

test("превью экономики совпадает с формулой сервера", () => {
  const a = sa.parseOverview(OVERVIEW).economics.assumptions;
  const p = sa.previewPeriod(350, 990, 30, a);
  assert.equal(p.credits, 1500);
  assert.equal(p.pricePerCredit.toFixed(4), "0.6600");
  assert.equal(p.vsPackagesPct.toFixed(1), "17.5");
  assert.equal(p.costAtFullUse.toFixed(2), "937.80");
  assert.equal(p.profitAtFullUse.toFixed(2), "2.70");
  assert.equal(p.marginPct.toFixed(1), "0.3");
  // need = 0.8·1.055 / (940.5/1500) = 1.3461… → 35 %
  assert.equal(p.safeMarkupPct, 35);
  assert.equal(sa.previewPeriod(0, 990, 30, a), null);
  assert.equal(sa.previewPeriod(350, 0, 30, a), null);
  // Другая комиссия меняет выручку и маржу.
  assert.ok(sa.previewPeriod(350, 990, 30, a, 0).marginPct > p.marginPct);
});

test("цвет маржи, примеры на неделю, формат чисел", () => {
  assert.equal(sa.marginTone("-0.1"), "fail");
  assert.equal(sa.marginTone(4.3), "wait");
  assert.equal(sa.marginTone("19.8"), "accent");
  assert.equal(sa.marginTone("abc"), "fail");
  const units = sa.parseOverview(OVERVIEW).units;
  const perWeek = sa.unitsPerWeek(350, units);
  assert.deepEqual(perWeek.map((r) => r.perWeek), [10, 87]);
  assert.match(perWeek[0].label, /^видео Seedance 2\.0 · 720p · 5 с \(35 кр\)$/);
  assert.deepEqual(sa.unitsPerWeek(3, units), []);
  const nb = (s) => s.replace(/[  ]/g, " ");
  assert.equal(nb(sa.som("9990.00")), "9 990 сом");
  assert.equal(nb(sa.som("0.66", 2)), "0,66 сом");
  assert.equal(nb(sa.pct("-21.3")), "−21,3 %");
  assert.equal(nb(sa.som(-74.4)), "−74 сом");
  assert.equal(nb(sa.som(-0.3)), "0 сом");
  assert.equal(nb(sa.num(-1234.5, 1)), "−1 234,5");
  assert.equal(sa.som("x"), "—");
});

test("состояние подписки в списке", () => {
  const base = sa.parseOverview(OVERVIEW).recent[0];
  assert.deepEqual(sa.subState(base), { label: "Действует", tone: "accent" });
  const now = Date.parse("2026-12-10T00:00:00Z");
  assert.equal(sa.subState({ ...base, live: false, startsAt: "2027-01-01T00:00:00Z" }, now).label, "Оплачена следом");
  assert.equal(sa.subState({ ...base, live: false, startsAt: "2026-11-01T00:00:00Z" }, now).label, "Закончилась");
  assert.equal(sa.subState({ ...base, status: "refunded", live: false }, now).label, "Деньги возвращены");
});

test("«На карточке сайта»: до X видео / изображений / текстовых запросов от недели (Fara 09.12)", () => {
  const o = sa.parseOverview({
    ...OVERVIEW,
    reach: [
      { kind: "text", model: "GPT-5.4 mini", credits: "0.4" },
      { kind: "video", model: "Seedance 2.0 Mini", credits: "17" },
      { kind: "image", model: "FLUX.2", credits: "22" },
      { kind: "audio", model: "x", credits: "1" },
      { kind: "video", model: "", credits: "5" },
      { kind: "image", model: "Bad", credits: "0" },
    ],
  });
  assert.deepEqual(o.reach.map((u) => [u.kind, u.credits]), [["text", 0.4], ["video", 17], ["image", 22]]);
  const nb = (v) => v.replace(/[\u00a0\u202f]/g, " ");
  assert.equal(nb(sa.reachText(1400, o.reach)), "до 82 видео · до 63 изображений · до 3 500 текстовых запросов");
  // «до 21 изображения», «до 1 текстового запроса»
  assert.equal(nb(sa.reachText(462, [{ kind: "image", model: "I", credits: 22 }])), "до 21 изображения");
  assert.equal(sa.reachText(1, [{ kind: "text", model: "T", credits: 1 }]), "до 1 текстового запроса");
  assert.equal(sa.reachText(10, [{ kind: "video", model: "V", credits: 17 }]), "");
  assert.equal(sa.reachText(0, o.reach), "");
  assert.deepEqual(sa.parseOverview(OVERVIEW).reach, []);
});

test("оплата в рублях (ЮKassa) подписана рублями, сомы — сомами (Fara 09.12)", () => {
  const nb = (v) => v.replace(/[\u00a0\u202f]/g, " ");
  const o = sa.parseOverview({
    ...OVERVIEW,
    recent: [
      { ...OVERVIEW.recent[0], id: 11, price: "1089.00", currency: "RUB" },
      { ...OVERVIEW.recent[0], id: 12, currency: undefined },
    ],
  });
  assert.equal(o.recent[0].currency, "RUB");
  assert.equal(o.recent[1].currency, "KGS");
  assert.equal(nb(sa.money("1089.00", "RUB")), "1 089 ₽");
  assert.equal(nb(sa.money("465.50", "RUB")), "465,50 ₽");
  assert.equal(nb(sa.money("990.00", "KGS")), "990 сом");
  assert.equal(nb(sa.money("990.00")), "990 сом");
  assert.equal(sa.money("x", "RUB"), "—");
});
