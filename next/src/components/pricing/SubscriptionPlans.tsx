"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { FiCheck, FiClock, FiRepeat, FiZap } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { apiLang } from "@/lib/apiLang";
import { trackFunnel } from "@/tools/funnel";
import {
  bestYearSaving,
  pickDescription,
  pickName,
  planAction,
  shortDate,
  somAmount,
  weekLeftShare,
  yearSavingPct,
} from "@/lib/subscriptions";
import type { SubCurrent, SubExample, SubPeriodKey, SubPlan, SubsResponse } from "@/lib/subscriptions";

/**
 * Подписки на /pricing (ТЗ Fara 08.12.2026, C2): недельная норма кредитов на месяц
 * или на год. Человек видит не только кредиты, но и сколько настоящих генераций
 * это даёт («≈ 2 видео Seedance 2.0 · 720p · 5 с в неделю»), и свою подписку:
 * сколько нормы осталось на этой неделе и когда придёт новая.
 *
 * Данные — GET /api/subscriptions/ (страница грузит один раз и передаёт сюда).
 * Оплата — POST /api/subscriptions/checkout/ → страница FreedomPay (только сомы).
 */
type Props = {
  data: SubsResponse;
  authed: boolean;
  /** куда вернуть после оплаты (страница пришла по ?from=…) */
  returnTo?: string;
};

type CheckoutAnswer = { redirect_url?: string; detail?: string; ends_at?: string; plan?: string };

export default function SubscriptionPlans({ data, authed, returnTo }: Props) {
  const { t, i18n } = useTranslation("common");
  const router = useRouter();
  const lang = apiLang(i18n.language);
  const plans = data.visible ? data.plans : [];
  const hasMonth = plans.some((p) => p.periods.month);
  const [period, setPeriod] = useState<SubPeriodKey>(hasMonth ? "month" : "year");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");

  if (!plans.length && !data.current) return null;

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
    return t("subscriptions.err_generic", { defaultValue: "Не удалось начать оплату. Попробуйте ещё раз." });
  };

  const onBuy = async (plan: SubPlan) => {
    if (busyId !== null) return;
    trackFunnel("subscription_click", { plan: plan.code, period: chosen, authed });
    if (!authed) {
      router.push(`/auth/signin?next=${encodeURIComponent(returnTo || "/pricing")}`);
      return;
    }
    setBusyId(plan.id);
    setError("");
    let leaving = false;
    try {
      const res = await fetchData<CheckoutAnswer>(
        "subscriptions/checkout/",
        "POST",
        { plan_id: plan.id, period: chosen, return_to: returnTo || "/pricing" },
        true,
      );
      const url = res.ok ? res.data?.redirect_url : "";
      if (url) {
        leaving = true;
        // Страница оплаты FreedomPay — чужой сайт: полный переход, не router.
        window.location.assign(url);
        return;
      }
      setError(errorText(res.status, (res.data || null) as CheckoutAnswer | null));
    } catch {
      setError(t("subscriptions.err_generic", { defaultValue: "Не удалось начать оплату. Попробуйте ещё раз." }));
    } finally {
      if (!leaving) setBusyId(null);
    }
  };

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
                    {p === "month"
                      ? t("subscriptions.period_month", { defaultValue: "Месяц" })
                      : t("subscriptions.period_year", { defaultValue: "Год" })}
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
                onBuy={() => void onBuy(plan)}
              />
            ))}
          </div>

          {error && (
            <p role="alert" className="mt-3 text-center text-sm font-medium text-red-500">
              {error}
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
                defaultValue: "Оплата в сомах: картой или в приложении банка на странице FreedomPay.",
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
  onBuy: () => void;
}) {
  const { t } = useTranslation("common");
  const info = plan.periods[period];
  if (!info) return null;
  const som = t("topup.som", { defaultValue: "сом" });
  const action = planAction(current, plan, period);
  const description = pickDescription(plan, lang);
  const yearSaving = period === "year" ? yearSavingPct(plan) : null;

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
                price: somAmount(info.price),
                som,
                defaultValue: "{{price}} {{som}} в месяц",
              })
            : t("subscriptions.price_year", {
                price: somAmount(info.price),
                som,
                defaultValue: "{{price}} {{som}} в год",
              })}
        </div>
        {period === "year" && (
          <div className="text-sm text-muted">
            {t("subscriptions.price_per_month", {
              price: somAmount(info.price_per_month),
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

      {plan.examples.length > 0 && (
        <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-surface-2 px-3.5 py-3">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">
            {t("subscriptions.examples_title", { defaultValue: "Норма недели — это, например:" })}
          </div>
          <ul className="flex flex-col gap-1 text-sm text-foreground">
            {plan.examples.map((example) => (
              <li key={`${example.kind}-${example.model}-${example.resolution}`} className="flex gap-2">
                <span aria-hidden className="mt-[0.45rem] h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
                <span>
                  <ExampleText example={example} />
                </span>
              </li>
            ))}
          </ul>
          <div className="text-[11px] text-muted">
            {t("subscriptions.examples_note", { defaultValue: "Что-то одно из списка или всего понемногу." })}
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

function ExampleText({ example }: { example: SubExample }) {
  const { t } = useTranslation("common");
  const amount = example.per_week.toLocaleString("ru-RU");
  if (example.kind === "video") {
    return (
      <>
        {t("subscriptions.example_video", {
          count: example.per_week,
          amount,
          model: example.model,
          resolution: example.resolution,
          seconds: example.seconds,
          defaultValue: "≈ {{amount}} видео {{model}} · {{resolution}} · {{seconds}} с",
        })}
      </>
    );
  }
  if (example.kind === "image") {
    return (
      <>
        {t("subscriptions.example_image", {
          count: example.per_week,
          amount,
          model: example.model,
          defaultValue: "≈ {{amount}} картинок {{model}}",
        })}
      </>
    );
  }
  return (
    <>
      {t("subscriptions.example_text", {
        count: example.per_week,
        amount,
        model: example.model,
        defaultValue: "≈ {{amount}} ответов {{model}}",
      })}
    </>
  );
}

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
