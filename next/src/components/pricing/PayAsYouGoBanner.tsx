"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { FiCheck } from "react-icons/fi";
import { useCurrency } from "@/hooks/useCurrency";
import { convertFromKgs } from "@/lib/currency";
import { fetchData } from "@/tools/fetchData";

/**
 * PAY-AS-YOU-GO banner — клиентский референс (скрин с другого сайта),
 * адаптированный под тёмную палитру EsAI. Используется в местах, где виден
 * баланс/пополнение (клиент явно попросил именно это — «где пополнять
 * баланс... добавь ещё тоже»):
 *  - /pricing, ДО карточек пакетов (TokenPackages) — так просил клиент;
 *    здесь это единственный <h1> страницы (старую плашку
 *    packages.subtitle/title/lead убрали из page.tsx как дублирующую).
 *  - главная страница, над превью тарифов (HomePricingPreview) — клиент
 *    попросил закрыть жалобу «не везде рубли есть» (валюту без /pricing
 *    было не переключить). На главной уже есть свой <h1> в HomeHero,
 *    поэтому здесь заголовок рендерится как <h2> (headingLevel="h2").
 *  - TopUpModal (клик по балансу ⚡ в шапке чата) и UserBalanceCard
 *    (баланс в /profile) — compact=true, тем же текстом, но «мелким
 *    шрифтом» (дословная просьба клиента), без бейджа-эйброу и без
 *    заголовка h1/h2 (там уже есть свой заголовок карточки/модалки).
 */
type Props = {
  headingLevel?: "h1" | "h2";
  /** Мелкий текстовый вариант для тесных мест (TopUpModal, UserBalanceCard) — без бейджа и без h1/h2. */
  compact?: boolean;
  /**
   * format() родителя, у которого стоит CurrencySwitch. Свой useCurrency() баннера
   * с ним не синхронизирован: после переключения валюты чип «Старт от» оставался
   * в старой валюте, пока карточки уже показывали новую.
   */
  format?: (priceKgs: number, somLabel?: string) => string;
  /**
   * На витрине продаются подписки (core/subscriptions): «Никаких подписок» стало
   * бы неправдой — заголовок и плашка говорят, что подписка по желанию.
   * null — ответа ещё нет (или сервер отказал): заголовок не обещает ни того, ни другого.
   * Не передано — баннер спросит сам (главная, профиль, пополнение).
   */
  subscriptions?: boolean | null;
};

/** Продаются ли подписки: один запрос на все баннеры вкладки; сбой — спросит следующий. */
let offeredCache: Promise<boolean | null> | null = null;
function fetchOffered(): Promise<boolean | null> {
  offeredCache ??= fetchData<{ visible?: boolean }>("subscriptions/", "GET", null, false)
    .then((res) => (res.ok && res.data ? Boolean(res.data.visible) : null))
    .catch(() => null)
    .then((visible) => {
      if (visible === null) offeredCache = null;
      return visible;
    });
  return offeredCache;
}

/**
 * Самый дешёвый активный пакет, в сомах. Один запрос на все баннеры вкладки: баннер
 * стоит сразу в нескольких местах. Раньше «от 190» было вписано в текст и осталось на
 * витрине, когда пакет за 190 сом сняли с продажи.
 *
 * Цена по акции (core/plans/sale.py) годится до конца акции: потом сервер отдаёт
 * обычную, и «Старт от» перечитывается. Без акции — раз в 15 минут (цену могли
 * поменять в админке). Раньше запрос был один на всю жизнь вкладки.
 */
type Cheapest = { price: number; until: number };
const PLAIN_TTL_MS = 15 * 60_000;
let cheapestCache: { promise: Promise<Cheapest | null>; until: number } | null = null;
function fetchCheapest(): Promise<Cheapest | null> {
  if (!cheapestCache || Date.now() >= cheapestCache.until) {
    // Пока запрос идёт, его ждут все баннеры вкладки.
    const entry: { promise: Promise<Cheapest | null>; until: number } = {
      promise: Promise.resolve(null),
      until: Number.POSITIVE_INFINITY,
    };
    entry.promise = fetchData<{ price: number; sale?: { seconds_left?: number } | null }[]>(
      "plans/packages/", "GET", null, false
    )
      .then((res) => {
        const rows = Array.isArray(res.data) ? res.data : [];
        const prices = rows.map((p) => Number(p.price)).filter((n) => Number.isFinite(n) && n > 0);
        if (!prices.length) throw new Error("no packages");
        const received = Date.now();
        const saleEnds = rows
          .map((p) => Number(p.sale?.seconds_left))
          .filter((s) => Number.isFinite(s) && s > 0)
          .map((s) => received + s * 1000);
        entry.until = Math.min(received + PLAIN_TTL_MS, ...saleEnds);
        return { price: Math.min(...prices), until: entry.until };
      })
      .catch(() => {
        if (cheapestCache === entry) cheapestCache = null; // следующий баннер попробует снова
        return null;
      });
    cheapestCache = entry;
  }
  return cheapestCache.promise;
}

export default function PayAsYouGoBanner({
  headingLevel = "h1",
  compact = false,
  format: parentFormat,
  subscriptions: known,
}: Props) {
  const { t, i18n } = useTranslation("common");
  const { cryptoEnabled, format: ownFormat, usdRate } = useCurrency();
  const format = parentFormat ?? ownFormat;
  const Heading = headingLevel;
  const [cheapest, setCheapest] = useState<number | null>(null);
  const [offered, setOffered] = useState<boolean | null>(null);
  const subscriptions = known === undefined ? offered : known;

  useEffect(() => {
    if (known !== undefined) return;
    let alive = true;
    void fetchOffered().then((visible) => {
      if (alive) setOffered(visible);
    });
    return () => {
      alive = false;
    };
  }, [known]);
  // Перечитать «Старт от», когда цена устарела (конец акции или 15 минут).
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    void fetchCheapest().then((got) => {
      if (!alive) return;
      // Сбой при перечитывании прежнюю цену не стирает.
      if (got) setCheapest(got.price);
      else if (refresh === 0) setCheapest(null);
      // setTimeout дольше ~24,8 сут срабатывает сразу — дальние сроки дробим; сбой — повтор через минуту.
      const wait = got ? Math.min(Math.max(0, got.until - Date.now()) + 500, 6 * 3600_000) : 60_000;
      timer = window.setTimeout(() => setRefresh((n) => n + 1), wait);
    });
    return () => {
      alive = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [refresh]);

  const usdt =
    cheapest !== null
      ? convertFromKgs(cheapest, "USD", 0, usdRate).toLocaleString(
          i18n.language === "en" ? "en-US" : "ru-RU",
          { maximumFractionDigits: 1 },
        )
      : "";

  const title = subscriptions === null
    ? t("packages.payg_title_neutral", { defaultValue: "Платите только за то, что используете." })
    : subscriptions
    ? t("packages.payg_title_subs", { defaultValue: "Платите как удобно: пакетами или подпиской." })
    : t("packages.payg_title", { defaultValue: "Никаких подписок. Платите только за то, что используете." });

  const checks = [
    subscriptions !== false
      ? t("packages.payg_check_optional_subscription", { defaultValue: "Подписка — по желанию" })
      : t("packages.payg_check_no_subscription", { defaultValue: "Без подписок" }),
    t("packages.payg_check_no_hidden_fees", { defaultValue: "Без скрытых платежей" }),
    // Пока цена не пришла — плашку не показываем, чем показывать неправду.
    ...(cheapest !== null
      ? [t("packages.payg_check_starts_from", {
          price: format(cheapest, t("topup.som", { defaultValue: "сом" })),
          defaultValue: "Старт от {{price}}",
        })]
      : []),
    // Плашка про крипту живёт вместе с самим способом оплаты: выключили
    // крипту в админке — обещание с витрины исчезло само.
    ...(cryptoEnabled && usdt
      ? [t("packages.payg_check_crypto", { amount: usdt, defaultValue: "От ≈ {{amount}} USDT в криптовалюте" })]
      : []),
  ];

  if (compact) {
    // Без text-center/items-center — наследует выравнивание родителя
    // (лево в UserBalanceCard, центр — заворачивается снаружи в TopUpModal).
    return (
      <div className="flex flex-col gap-1">
        <p className="text-xs font-semibold text-foreground">{title}</p>
        <p className="text-[11px] text-muted leading-snug">
          {t("packages.payg_subtitle", {
            defaultValue:
              "Пополняете баланс — и тратите его только на реальное использование нейросетей. Не пользуетесь — ничего не списываем.",
          })}
        </p>
        <p className="text-[11px] text-muted">{checks.join(" · ")}</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center gap-2 text-center px-4 pb-2">
      <span className="px-3 py-1 rounded-full bg-accent/15 border border-accent/30 text-[11px] font-bold tracking-wider text-accent-strong uppercase">
        {t("packages.payg_badge", { defaultValue: "PAY-AS-YOU-GO" })}
      </span>

      <Heading className="text-2xl sm:text-3xl font-bold max-w-2xl">{title}</Heading>

      <p className="text-muted text-sm sm:text-base max-w-xl">
        {t("packages.payg_subtitle", {
          defaultValue:
            "Пополняете баланс — и тратите его только на реальное использование нейросетей. Не пользуетесь — ничего не списываем.",
        })}
      </p>

      <div className="flex flex-wrap items-center justify-center gap-2 mt-1">
        {checks.map((label) => (
          <span
            key={label}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-surface-2 border border-border text-xs sm:text-sm font-medium text-foreground"
          >
            <FiCheck className="text-accent-strong shrink-0" size={14} />
            {label}
          </span>
        ))}
      </div>
    </div>
  );
}
