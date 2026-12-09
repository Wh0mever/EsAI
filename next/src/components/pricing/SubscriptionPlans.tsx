"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { FiCheck, FiClock, FiRepeat, FiZap } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { apiLang } from "@/lib/apiLang";
import { trackFunnel } from "@/tools/funnel";
import { refreshKgsMethods } from "@/hooks/useCurrency";
import KgsMethodModal from "@/components/payments/KgsMethodModal";
import { isQrInvoice } from "@/lib/qrpay";
import { saveQrSession } from "@/lib/qrSession";
import { rubText } from "@/lib/currency";
import type { Currency, KgsMethod, KgsMethodKey } from "@/lib/currency";
import type { QrInvoice } from "@/types/qrpay";
import {
  bestYearSaving,
  pickDescription,
  pickName,
  planAction,
  reachRows,
  rubAmount,
  shortDate,
  somAmount,
  subPayRoute,
  weekLeftShare,
  yearSavingPct,
} from "@/lib/subscriptions";
import type { SubCurrent, SubPeriodKey, SubPlan, SubReachKind, SubsResponse } from "@/lib/subscriptions";

const QrCheckoutModal = dynamic(() => import("@/components/payments/qr/QrCheckoutModal"), { ssr: false });

/**
 * Подписки на /pricing (ТЗ Fara 08.12.2026, C2): недельная норма кредитов на месяц
 * или на год. Человек видит не только кредиты, но и сколько генераций это даёт —
 * «До X видео / изображений / текстовых запросов» в неделю, как у пакетов кредитов
 * (Fara 09.12), — и свою подписку: сколько нормы осталось на этой неделе и когда
 * придёт новая.
 *
 * Данные — GET /api/subscriptions/ (страница грузит один раз и передаёт сюда).
 * Оплата — POST /api/subscriptions/checkout/ теми же путями, что у пакетов (Fara 09.12:
 * «надо же и qr и рубли тоже»): валюта страницы «рубли» — ЮKassa, цены на карточках
 * в рублях; сомы — окно выбора способа (единый QR — наш экран с кодом, банк или
 * карта — страница FreedomPay); выбора нет — сразу страница FreedomPay, как раньше.
 * Криптой подписку не оплатить — при валюте «крипта» цены и оплата в сомах.
 */
type Props = {
  data: SubsResponse;
  authed: boolean;
  /** куда вернуть после оплаты (страница пришла по ?from=…) */
  returnTo?: string;
  /** валюта страницы (переключатель над тарифами) */
  currency?: Currency;
  /** курс сом → рубль витрины (useCurrency().rate) — тот же, по которому считает сервер */
  rubRate?: number;
  /** способы оплаты в сомах для окна выбора; пусто — сразу страница FreedomPay */
  kgsMethods?: KgsMethod[];
  /** подписка оплачена на нашем экране (QR) — странице пора перечитать подписки */
  onPaid?: () => void;
  /**
   * Открыто окно выбора способа, экран QR или идёт уход на страницу оплаты: попап скидки
   * «при уходе» поверх них не нужен (как onPurchaseStart/End у пакетов).
   */
  onPaymentUi?: (open: boolean) => void;
};

type CheckoutAnswer = { redirect_url?: string; detail?: string; ends_at?: string; plan?: string };
type CheckoutExtra = { pay_currency?: "RUB"; method?: KgsMethodKey };

export default function SubscriptionPlans({
  data,
  authed,
  returnTo,
  currency = "KGS",
  rubRate = 0,
  kgsMethods = [],
  onPaid,
  onPaymentUi,
}: Props) {
  const { t, i18n } = useTranslation("common");
  const router = useRouter();
  const lang = apiLang(i18n.language);
  const plans = data.visible ? data.plans : [];
  const hasMonth = plans.some((p) => p.periods.month);
  const [period, setPeriod] = useState<SubPeriodKey>(hasMonth ? "month" : "year");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");
  // Окно выбора способа оплаты в сомах — для какого тарифа открыто.
  const [chooser, setChooser] = useState<SubPlan | null>(null);
  const [methodBusy, setMethodBusy] = useState<KgsMethodKey | null>(null);
  const [methodError, setMethodError] = useState("");
  // Свой экран оплаты по единому QR.
  const [qr, setQr] = useState<{ initial: QrInvoice; plan: SubPlan } | null>(null);
  // Запрос уже идёт: второй клик не заводит второй платёж (состояние React догоняет не сразу).
  const busyRef = useRef(false);
  // Окно выбора закрыли, пока шёл запрос, — его ответ уже некуда показывать.
  const session = useRef(0);

  const paymentUi = Boolean(chooser || qr || busyId !== null);
  const announced = useRef(false);
  useEffect(() => {
    // Сообщаем только о переменах: «конец оплаты» при первом показе страницы сбросил бы
    // флаг, поставленный пакетами.
    if (paymentUi === announced.current) return;
    announced.current = paymentUi;
    onPaymentUi?.(paymentUi);
  }, [paymentUi, onPaymentUi]);

  if (!plans.length && !data.current) return null;

  // Рубли — только при валюте страницы «рубли» и известном курсе; иначе сомы.
  const rub = currency === "RUB" && rubRate > 0;
  const som = t("topup.som", { defaultValue: "сом" });
  // Рубли — сумма от сервера (его курс и округление: ровно её спишет ЮKassa); старый ответ
  // без неё — пересчёт по курсу страницы.
  const money = (kgs: string | number, serverRub?: string) => {
    if (!rub) return somAmount(kgs);
    const fromServer = serverRub ? Number(serverRub) : NaN;
    return Number.isFinite(fromServer) && fromServer > 0 ? rubText(fromServer) : rubAmount(kgs, rubRate);
  };
  const unit = rub ? "₽" : som;

  const saving = bestYearSaving(plans);
  const periods: SubPeriodKey[] = (["month", "year"] as SubPeriodKey[]).filter((p) =>
    plans.some((plan) => plan.periods[p]),
  );
  // Список тарифов могли перечитать (в админке убрали годовую цену) — выбранный
  // срок без тарифов не оставляем пустым.
  const chosen: SubPeriodKey = periods.includes(period) ? period : (periods[0] ?? "month");
  const shown = plans.filter((p) => p.periods[chosen]);
  // Подпись есть хотя бы у одного тарифа — место под неё держат все карточки,
  // иначе цены и кнопки в соседних карточках встают на разной высоте.
  const reserveDescription = shown.some((p) => pickDescription(p, lang));

  const errorText = (status: number, answer: CheckoutAnswer | null): string => {
    const code = answer?.detail || "";
    if (status === 401) {
      return t("subscriptions.err_session", { defaultValue: "Сессия истекла. Войдите снова, чтобы продолжить." });
    }
    if (code === "change_after_end") {
      return t("subscriptions.err_change", {
        plan: answer?.plan || "",
        date: shortDate(answer?.ends_at, lang),
        defaultValue:
          "Сейчас действует «{{plan}}» — сменить тариф можно после {{date}}. Не хватает кредитов — докупите пакет ниже.",
      });
    }
    if (code === "subscriptions_closed") {
      return t("subscriptions.err_closed", { defaultValue: "Подписки сейчас недоступны." });
    }
    if (code === "plan_unavailable") {
      return t("subscriptions.err_unavailable", {
        defaultValue: "Этот тариф больше не продаётся. Обновите страницу.",
      });
    }
    // Способ и единый QR — те же отказы и те же слова, что у пакетов (окно выбора общее).
    if (code === "method_unavailable") {
      return t("kgspay.err_method_unavailable", { defaultValue: "Этот способ сейчас недоступен. Выберите другой." });
    }
    if (code === "qr_too_often") {
      return t("kgspay.err_qr_too_often", {
        defaultValue: "Слишком много попыток — подождите минуту и попробуйте снова.",
      });
    }
    if (code === "qr_too_many_open_invoices") {
      return t("kgspay.err_qr_too_many", {
        defaultValue: "Слишком много открытых QR-кодов. Подождите несколько минут и попробуйте снова.",
      });
    }
    if (code === "qr_request_failed" || code === "qr_config_error") {
      return t("kgspay.err_qr_unavailable", {
        defaultValue: "Оплата по QR сейчас недоступна. Попробуйте позже или выберите другой способ.",
      });
    }
    if (status >= 500 || code.startsWith("yookassa") || code.startsWith("freedompay") || code === "currency_rate_invalid") {
      return t("topup.err_payment_unavailable", {
        defaultValue:
          "Не удалось открыть страницу оплаты. Попробуйте ещё раз через минуту или выберите другой способ оплаты.",
      });
    }
    return t("subscriptions.err_generic", { defaultValue: "Не удалось начать оплату. Попробуйте ещё раз." });
  };

  const openChooser = (plan: SubPlan) => {
    setError("");
    setMethodError("");
    setMethodBusy(null);
    setChooser(plan);
  };

  const closeChooser = () => {
    session.current += 1;
    setChooser(null);
    setMethodBusy(null);
    setMethodError("");
  };

  /**
   * Начать оплату. extra.method — способ из окна выбора (сомы); pay_currency RUB — ЮKassa.
   * В ответ — ссылка на страницу оплаты (уходим туда) или, для единого QR, счёт для
   * нашего экрана с кодом.
   */
  const start = async (plan: SubPlan, extra: CheckoutExtra = {}) => {
    if (busyRef.current) return;
    busyRef.current = true;
    const viaChooser = Boolean(extra.method);
    const fail = (text: string) => (viaChooser ? setMethodError(text) : setError(text));
    const mySession = session.current;
    const dismissed = () => viaChooser && mySession !== session.current;
    let leaving = false;
    // Выбор способа выключили, пока вкладка была открыта: платим как раньше, без способа.
    let retryPlain = false;
    setBusyId(plan.id);
    setError("");
    if (viaChooser) {
      setMethodBusy(extra.method ?? null);
      setMethodError("");
    }
    try {
      const res = await fetchData<CheckoutAnswer | QrInvoice>(
        "subscriptions/checkout/",
        "POST",
        { plan_id: plan.id, period: chosen, return_to: returnTo || "/pricing", ...extra },
        true,
      );
      if (dismissed()) return;
      if (res.ok && isQrInvoice(res.data)) {
        // Единый QR: страницы банка нет — свой экран с кодом. Номер заказа запоминаем:
        // вернувшись из приложения банка на перезагруженную страницу, человек увидит «Оплачено».
        saveQrSession({ order_id: res.data.order_id, package_name: res.data.package?.name || undefined });
        session.current += 1;
        setChooser(null);
        setQr({ initial: res.data, plan });
        return;
      }
      const answer = (res.data || null) as CheckoutAnswer | null;
      const url = res.ok ? answer?.redirect_url : "";
      if (url) {
        leaving = true;
        // Страница оплаты (FreedomPay, ЮKassa) — чужой сайт: полный переход, не router.
        window.location.assign(url);
        return;
      }
      if (viaChooser && (answer?.detail || res.error) === "method_unavailable") {
        // Список способов во вкладке устарел (его меняют в админке без выкладки).
        const fresh = await refreshKgsMethods();
        if (dismissed()) return;
        if (fresh.length === 0) {
          retryPlain = true;
          return;
        }
      }
      fail(errorText(res.status, answer ?? { detail: res.error }));
    } catch {
      if (!dismissed()) {
        fail(t("subscriptions.err_generic", { defaultValue: "Не удалось начать оплату. Попробуйте ещё раз." }));
      }
    } finally {
      if (!leaving) {
        busyRef.current = false;
        setBusyId(null);
        if (viaChooser) setMethodBusy(null);
      }
      if (retryPlain) {
        closeChooser();
        void start(plan);
      }
    }
  };

  const onBuy = (plan: SubPlan) => {
    if (busyRef.current) return;
    trackFunnel("subscription_click", { plan: plan.code, period: chosen, authed });
    if (!authed) {
      router.push(`/auth/signin?next=${encodeURIComponent(returnTo || "/pricing")}`);
      return;
    }
    const route = subPayRoute(rub ? "RUB" : "KGS", kgsMethods.length);
    if (route === "choose") {
      openChooser(plan);
      return;
    }
    void start(plan, route === "rub" ? { pay_currency: "RUB" } : {});
  };

  const periodLabel = (p: SubPeriodKey) =>
    p === "month"
      ? t("subscriptions.period_month", { defaultValue: "Месяц" })
      : t("subscriptions.period_year", { defaultValue: "Год" });

  return (
    <section id="subscriptions" className="w-full px-4 lg:px-40 scroll-mt-24" aria-labelledby="subscriptions-title">
      <div className="flex flex-col items-center gap-2 text-center">
        <span className="rounded-full border border-accent/30 bg-accent/15 px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-accent-strong">
          {t("subscriptions.badge", { defaultValue: "Подписка" })}
        </span>
        <h2 id="subscriptions-title" className="max-w-2xl text-2xl font-bold text-foreground sm:text-3xl">
          {t("subscriptions.title", { defaultValue: "Кредиты каждую неделю — дешевле пакетов" })}
        </h2>
        <p className="max-w-xl text-sm text-muted sm:text-base">
          {t("subscriptions.subtitle", {
            defaultValue:
              "Каждые 7 дней на баланс приходит норма кредитов. Неистраченное за неделю сгорает, купленные пакетами кредиты — никогда.",
          })}
        </p>
        {data.staff_preview && plans.length > 0 && (
          <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-semibold text-amber-600 dark:text-amber-300">
            {t("subscriptions.staff_preview", {
              defaultValue: "Видно только сотрудникам: продажа открыта в режиме проверки",
            })}
          </p>
        )}
      </div>

      {data.current && <CurrentSubscription current={data.current} lang={lang} />}

      {plans.length > 0 && (
        <>
          {periods.length > 1 && (
            <div className="mt-5 flex justify-center">
              <div
                role="radiogroup"
                aria-label={t("subscriptions.period_label", { defaultValue: "Срок подписки" })}
                className="inline-flex rounded-full border border-border bg-surface-2 p-1"
              >
                {periods.map((p) => (
                  <button
                    key={p}
                    type="button"
                    role="radio"
                    aria-checked={chosen === p}
                    onClick={() => setPeriod(p)}
                    className={`flex items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-semibold transition-colors cursor-pointer ${
                      chosen === p ? "bg-accent text-on-accent" : "text-muted hover:text-foreground"
                    }`}
                  >
                    {periodLabel(p)}
                    {p === "year" && saving !== null && (
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                          chosen === p ? "bg-on-accent/20" : "bg-accent/15 text-accent-strong"
                        }`}
                      >
                        {t("subscriptions.year_saving", { pct: saving, defaultValue: "до −{{pct}} %" })}
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="mt-5 -mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-2 sm:mx-0 sm:grid sm:grid-cols-2 sm:overflow-visible sm:px-0 xl:grid-cols-4">
            {shown.map((plan) => (
              <PlanCard
                key={plan.id}
                plan={plan}
                period={chosen}
                lang={lang}
                authed={authed}
                current={data.current}
                reserveDescription={reserveDescription}
                busy={busyId === plan.id}
                disabled={busyId !== null}
                money={money}
                unit={unit}
                onBuy={() => onBuy(plan)}
              />
            ))}
          </div>

          {error && (
            <p role="alert" className="mt-3 text-center text-sm font-medium text-red-500">
              {error}
            </p>
          )}

          {currency === "USD" && (
            <p className="mx-auto mt-3 max-w-xl text-center text-xs text-muted">
              {t("subscriptions.no_crypto", {
                defaultValue: "Подписку можно оплатить в сомах или рублях. Криптовалютой — только пакеты кредитов.",
              })}
            </p>
          )}

          <ul className="mx-auto mt-5 grid max-w-3xl gap-2 text-sm text-muted sm:grid-cols-2">
            {[
              t("subscriptions.rule_week", {
                defaultValue: "Норма приходит сразу после оплаты и дальше каждые 7 дней.",
              }),
              t("subscriptions.rule_burn", {
                defaultValue:
                  "Неистраченное за неделю сгорает. Купленные пакетами кредиты не сгорают и тратятся после нормы.",
              }),
              t("subscriptions.rule_renew", {
                defaultValue: "Без автосписаний: продлеваете сами, когда удобно, — срок прибавится к текущему.",
              }),
              t("subscriptions.rule_pay", {
                defaultValue: "Оплата в сомах — по QR, в приложении банка или картой; в рублях — через ЮKassa.",
              }),
            ].map((rule) => (
              <li key={rule} className="flex gap-2">
                <FiCheck className="mt-0.5 shrink-0 text-accent-strong" aria-hidden />
                <span>{rule}</span>
              </li>
            ))}
          </ul>
        </>
      )}

      {/* Окно выбора способа — то же, что у пакетов. Модалка на экране одна: при
          открытом экране QR окно выбора не рисуется. */}
      {chooser && !qr && (
        <KgsMethodModal
          open
          methods={kgsMethods}
          packageName={`${pickName(chooser, lang)} · ${periodLabel(chosen)}`}
          priceLabel={`${somAmount(chooser.periods[chosen]?.price ?? 0)} ${som}`}
          busyKey={methodBusy}
          error={methodError}
          onPick={(method) => void start(chooser, { method })}
          onClose={closeChooser}
        />
      )}

      {/* Экран оплаты по единому QR. Закрытие окна счёт не отменяет: человек мог уже
          платить в приложении банка — оплата придёт и оформит подписку сама. */}
      {qr && (
        <QrCheckoutModal
          open
          initial={qr.initial}
          returnTo={returnTo}
          onPaid={() => {
            try {
              window.dispatchEvent(new CustomEvent("balance:refresh"));
            } catch {}
            onPaid?.();
          }}
          onOtherMethod={() => {
            const plan = qr.plan;
            setQr(null);
            openChooser(plan);
          }}
          onClose={() => setQr(null)}
        />
      )}
    </section>
  );
}

function PlanCard({
  plan,
  period,
  lang,
  authed,
  current,
  reserveDescription,
  busy,
  disabled,
  money,
  unit,
  onBuy,
}: {
  plan: SubPlan;
  period: SubPeriodKey;
  lang: string;
  authed: boolean;
  current: SubCurrent | null;
  reserveDescription: boolean;
  busy: boolean;
  disabled: boolean;
  /** сумма в валюте страницы из цены в сомах («990» → «990» или «1 089») */
  money: (kgs: string | number, serverRub?: string) => string;
  /** подпись валюты: «сом» или «₽» */
  unit: string;
  onBuy: () => void;
}) {
  const { t } = useTranslation("common");
  const info = plan.periods[period];
  if (!info) return null;
  const som = unit;
  const action = planAction(current, plan, period);
  const description = pickDescription(plan, lang);
  const yearSaving = period === "year" ? yearSavingPct(plan) : null;
  const reach = reachRows(plan.reach);

  const buttonLabel = !authed
    ? t("subscriptions.login_to_buy", { defaultValue: "Войдите, чтобы оформить" })
    : action.kind === "renew"
      ? t("subscriptions.renew", { defaultValue: "Продлить" })
      : t("subscriptions.buy", { defaultValue: "Оформить" });

  return (
    <div
      className={`flex w-[86%] shrink-0 snap-center flex-col gap-3 rounded-2xl bg-surface p-4 sm:w-auto sm:p-5 ${
        plan.featured ? "border-2 border-accent shadow-lg shadow-accent/10" : "border border-border"
      }`}
    >
      <div className="flex min-h-[1.75rem] flex-wrap items-center justify-between gap-2">
        <span className="text-lg font-bold uppercase tracking-wide text-foreground">{pickName(plan, lang)}</span>
        {plan.featured && (
          <span className="rounded-full bg-accent/15 px-2.5 py-1 text-[11px] font-semibold text-accent-strong">
            {t("subscriptions.featured", { defaultValue: "Популярный" })}
          </span>
        )}
      </div>
      {(description || reserveDescription) && (
        <p className="-mt-1 text-sm text-muted sm:min-h-[2.5rem]">{description}</p>
      )}

      <div>
        {/* Крупно — число, под ним — подпись: «1 400 кредитов в неделю» одной строкой не влезает
            в узкую карточку и ломается на три, а у соседних карточек цены встают вразнобой.
            Читалке — целая фраза. */}
        <div className="flex flex-col gap-1 text-foreground">
          <span className="sr-only">
            {t("subscriptions.weekly_credits", {
              count: plan.weekly_credits,
              amount: plan.weekly_credits.toLocaleString("ru-RU"),
              defaultValue: "{{amount}} кредитов в неделю",
            })}
          </span>
          <span aria-hidden className="text-4xl font-extrabold leading-none tabular-nums">
            {plan.weekly_credits.toLocaleString("ru-RU")}
          </span>
          <span aria-hidden className="text-sm font-semibold text-muted">
            {t("subscriptions.weekly_unit", { count: plan.weekly_credits, defaultValue: "кредитов в неделю" })}
          </span>
        </div>
        <div className="mt-1 text-sm text-muted">
          {period === "month"
            ? t("subscriptions.credits_month", {
                count: info.credits,
                amount: info.credits.toLocaleString("ru-RU"),
                defaultValue: "≈ {{amount}} кредитов за месяц",
              })
            : t("subscriptions.credits_year", {
                count: info.credits,
                amount: info.credits.toLocaleString("ru-RU"),
                defaultValue: "{{amount}} кредитов за год",
              })}
        </div>
        <div className="mt-2 text-xl font-bold text-foreground">
          {period === "month"
            ? t("subscriptions.price_month", {
                price: money(info.price, info.price_rub),
                som,
                defaultValue: "{{price}} {{som}} в месяц",
              })
            : t("subscriptions.price_year", {
                price: money(info.price, info.price_rub),
                som,
                defaultValue: "{{price}} {{som}} в год",
              })}
        </div>
        {period === "year" && (
          <div className="text-sm text-muted">
            {t("subscriptions.price_per_month", {
              price: money(info.price_per_month, info.price_per_month_rub),
              som,
              defaultValue: "≈ {{price}} {{som}} в месяц",
            })}
          </div>
        )}
        <div className="mt-2 flex flex-wrap gap-1.5">
          {typeof info.vs_packages_pct === "number" && info.vs_packages_pct > 0 && (
            <span className="rounded-full border border-accent/40 bg-accent/10 px-2 py-0.5 text-[11px] font-semibold text-accent-strong">
              {t("subscriptions.vs_packages", {
                pct: info.vs_packages_pct,
                defaultValue: "кредит на {{pct}} % дешевле пакетов",
              })}
            </span>
          )}
          {yearSaving !== null && (
            <span className="rounded-full border border-border bg-surface-2 px-2 py-0.5 text-[11px] font-semibold text-foreground">
              {t("subscriptions.year_vs_month", {
                pct: yearSaving,
                defaultValue: "на {{pct}} % выгоднее помесячной",
              })}
            </span>
          )}
        </div>
      </div>

      {/* «До X видео / изображений / текстовых запросов» в неделю — как у пакетов кредитов
          (Fara 09.12): максимум недельного лимита на одной, самой доступной модели. */}
      {reach.length > 0 && (
        <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-surface-2 px-3.5 py-3">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">
            {t("subscriptions.reach_title", { defaultValue: "Недельного лимита хватит на" })}
          </div>
          <ul className="flex flex-col gap-1 text-sm font-semibold text-foreground">
            {reach.map((row) => (
              <li key={row.kind}>
                {t(`subscriptions.reach_${row.kind}`, {
                  count: row.count,
                  amount: row.count.toLocaleString("ru-RU"),
                  defaultValue: REACH_FALLBACK[row.kind],
                })}
              </li>
            ))}
          </ul>
          <div className="text-[11px] text-muted">
            {t("subscriptions.reach_note", {
              defaultValue:
                "Возможности можно комбинировать в рамках общего недельного лимита. Максимум указан для одной, самой доступной модели.",
            })}
          </div>
        </div>
      )}

      {action.kind === "blocked" ? (
        <div className="mt-auto rounded-xl border border-border bg-surface-2 px-3 py-2.5 text-center text-xs text-muted">
          {t("subscriptions.blocked", {
            date: shortDate(action.until, lang),
            defaultValue: "Сменить тариф можно после {{date}}",
          })}
        </div>
      ) : (
        <button
          type="button"
          onClick={onBuy}
          disabled={disabled}
          aria-busy={busy}
          className="mt-auto inline-flex items-center justify-center gap-2 rounded-xl bg-accent py-3 text-sm font-bold uppercase tracking-wide text-on-accent transition-colors hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
        >
          {action.kind === "renew" ? <FiRepeat aria-hidden /> : <FiZap aria-hidden />}
          {busy ? t("subscriptions.wait", { defaultValue: "Открываем оплату…" }) : buttonLabel}
        </button>
      )}
    </div>
  );
}

const REACH_FALLBACK: Record<SubReachKind, string> = {
  video: "🎬 До {{amount}} видео",
  image: "🎨 До {{amount}} изображений",
  text: "💬 До {{amount}} текстовых запросов",
};

function CurrentSubscription({ current, lang }: { current: SubCurrent; lang: string }) {
  const { t } = useTranslation("common");
  const week = current.week;
  const share = weekLeftShare(week);
  const next = current.next;
  // Неделя кончается вместе со сроком: новой нормы не будет, если не продлить.
  const lastWeek = Boolean(
    week && current.ends_at && new Date(week.ends_at).getTime() >= new Date(current.ends_at).getTime(),
  );

  if (!current.active) {
    if (!next) return null;
    return (
      <div className="mx-auto mt-5 max-w-2xl rounded-2xl border border-accent/40 bg-accent/5 p-4 text-sm text-foreground">
        <FiClock className="mr-1.5 inline text-accent-strong" aria-hidden />
        {t("subscriptions.current_queued", {
          plan: pickName(next.plan, lang),
          date: shortDate(next.starts_at, lang),
          defaultValue: "Подписка «{{plan}}» начнётся {{date}}",
        })}
      </div>
    );
  }

  return (
    <div className="mx-auto mt-5 flex max-w-2xl flex-col gap-2 rounded-2xl border border-accent/40 bg-accent/5 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-semibold text-foreground">
          {t("subscriptions.current_title", {
            plan: current.plan ? pickName(current.plan, lang) : "",
            defaultValue: "Ваша подписка «{{plan}}»",
          })}
        </span>
        <span className="text-sm text-muted">
          {t("subscriptions.current_until", {
            date: shortDate(current.ends_at, lang),
            defaultValue: "действует до {{date}}",
          })}
        </span>
      </div>
      {week && (
        <>
          <div
            className="h-2 w-full overflow-hidden rounded-full bg-surface-2"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={week.credits}
            aria-valuenow={week.left}
          >
            <div className="h-full rounded-full bg-accent transition-all" style={{ width: `${Math.round(share * 100)}%` }} />
          </div>
          <div className="flex flex-wrap justify-between gap-2 text-sm">
            <span className="text-foreground">
              {t("subscriptions.current_week", {
                count: week.credits,
                left: week.left.toLocaleString("ru-RU"),
                amount: week.credits.toLocaleString("ru-RU"),
                defaultValue: "На этой неделе осталось {{left}} из {{amount}} кредитов",
              })}
            </span>
            <span className="text-muted">
              {lastWeek && !next
                ? t("subscriptions.current_last_week", {
                    defaultValue: "последняя неделя срока — продлите, чтобы норма приходила дальше",
                  })
                : t("subscriptions.current_reset", {
                    date: shortDate(week.ends_at, lang),
                    defaultValue: "новая норма — {{date}}",
                  })}
            </span>
          </div>
        </>
      )}
      {next && (
        <div className="text-sm text-muted">
          {t("subscriptions.current_next", {
            plan: pickName(next.plan, lang),
            date: shortDate(next.starts_at, lang),
            defaultValue: "Следом — «{{plan}}» с {{date}}",
          })}
        </div>
      )}
    </div>
  );
}
