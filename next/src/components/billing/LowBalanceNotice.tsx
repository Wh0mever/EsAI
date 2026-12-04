"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { FiAlertTriangle, FiGift, FiX, FiZap } from "react-icons/fi";
import { ensureAccess, fetchData } from "@/tools/fetchData";
import { requestTopUp } from "@/lib/topupRequest";

/**
 * Напоминания о кредитах (ТЗ клиента 09.11 и 04.12.2026).
 *
 * Что показывать, решает сервер (/api/plans/balance/ → low_balance, plans/low_balance.py):
 *  - покупателю — 20 % и 10 % от баланса в начале цикла (остаток + купленное),
 *    каждое один раз за цикл; показанное держится между разделами и устройствами,
 *    пока его не закроют;
 *  - тому, кто ещё не платил, — предложение первой покупки, когда бесплатные кредиты
 *    кончились: не чаще раза в сутки (сервер) и не больше одного за сессию (здесь).
 * Каждое действие (показ, закрытие, кнопка) уходит на сервер событием с разделом —
 * по ним отчёт в админке связывает напоминания с оплатами.
 *
 * Плашка сверху справа под шапкой: ничего не блокирует, генерацию не трогает.
 * Окно нехватки кредитов при запуске генерации — отдельное и остаётся как было.
 */

type Low = { kind?: "low"; level: number; cycle: number; base: number; shown?: boolean };
type First = { kind: "first"; cycle: number; new: boolean };
type Notice = Low | First;

const POLL_MS = 120_000;
const SESSION_KEY = "esai-first-purchase-prompt";

function hiddenOn(pathname: string | null): boolean {
  if (!pathname) return true;
  return (
    pathname.startsWith("/pricing") ||
    pathname.startsWith("/admin-new") ||
    pathname.startsWith("/auth") ||
    pathname === "/save"
  );
}

function isStudio(pathname: string | null): boolean {
  return !!pathname && (pathname === "/studio" || pathname.startsWith("/studio/") || pathname.startsWith("/tg/studio"));
}

const isFirst = (n: Notice): n is First => n.kind === "first";
const sameNotice = (a: Notice | null, b: Notice) =>
  !!a && (isFirst(a) ? isFirst(b) : !isFirst(b) && a.level === b.level && a.cycle === b.cycle);

function sendEvent(event: string, body: Record<string, unknown>) {
  return fetchData<{ ok: boolean; cycle: number }>(
    "plans/balance/notice-event/",
    "POST",
    { event, section: window.location.pathname, ...body },
    true,
  ).catch(() => null);
}

export default function LowBalanceNotice() {
  const { t } = useTranslation("common");
  const pathname = usePathname();
  const router = useRouter();
  const [notice, setNotice] = useState<Notice | null>(null);
  const current = useRef<Notice | null>(null);
  const busy = useRef(false);
  const path = useRef(pathname);
  useEffect(() => {
    path.current = pathname;
  }, [pathname]);

  const show = useCallback((n: Notice | null) => {
    current.current = n;
    setNotice(n);
  }, []);

  const check = useCallback(async () => {
    if (busy.current || typeof document === "undefined" || document.visibilityState !== "visible") return;
    if (hiddenOn(path.current)) return;
    busy.current = true;
    try {
      if (!(await ensureAccess())) return;
      const res = await fetchData<{ low_balance?: Notice | null }>("plans/balance/", "GET", null, true);
      if (!res?.ok) return;
      const n = res.data?.low_balance ?? null;
      if (!n) {
        if (current.current) show(null); // купили, бонус или закрыли на другом устройстве
        return;
      }
      if (sameNotice(current.current, n)) return;
      if (isFirst(n)) {
        if (n.new) {
          // Не больше одного предложения за сессию: закрыли — до следующего захода не показываем.
          try {
            if (sessionStorage.getItem(SESSION_KEY)) return;
            sessionStorage.setItem(SESSION_KEY, "1");
          } catch {
            /* приватный режим — опираемся на суточный предел сервера */
          }
          const r = await sendEvent("credits_first_purchase_prompt_shown", { source: "banner" });
          if (!r?.ok || !r.data?.ok) return;
          show({ ...n, new: false, cycle: r.data.cycle });
          return;
        }
        show(n);
        return;
      }
      if (!n.shown) {
        void sendEvent(`credits_warning_${n.level}_shown`, { level: n.level, cycle: n.cycle, source: "banner" });
      }
      show({ ...n, shown: true });
    } catch {
      /* сеть — проверим в следующий раз */
    } finally {
      busy.current = false;
    }
  }, [show]);

  // Смена страницы, «balance:refresh» после генерации/оплаты, возврат во вкладку и редкий опрос.
  useEffect(() => {
    if (hiddenOn(pathname)) return;
    // Следующим тиком: проверка асинхронная, в теле эффекта состояние не трогаем.
    const id = window.setTimeout(() => void check(), 0);
    return () => window.clearTimeout(id);
  }, [pathname, check]);

  useEffect(() => {
    const onRefresh = () => void check();
    const onVisible = () => document.visibilityState === "visible" && void check();
    window.addEventListener("balance:refresh", onRefresh);
    document.addEventListener("visibilitychange", onVisible);
    const timer = window.setInterval(() => void check(), POLL_MS);
    return () => {
      window.removeEventListener("balance:refresh", onRefresh);
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(timer);
    };
  }, [check]);

  if (!notice || hiddenOn(pathname)) return null;

  const first = isFirst(notice);
  const urgent = !first && notice.level <= 10;
  const from = encodeURIComponent(pathname || "/");

  const close = () => {
    if (first) void sendEvent("credits_first_purchase_prompt_closed", { cycle: notice.cycle, source: "close" });
    else void sendEvent(`credits_warning_${notice.level}_closed`, { level: notice.level, cycle: notice.cycle, source: "close" });
    show(null);
  };

  const onCta = () => {
    if (first) {
      void sendEvent("credits_first_purchase_prompt_click", { cycle: notice.cycle, source: "button" });
      show(null);
      router.push(`${isStudio(pathname) ? "/pricing/studio" : "/pricing"}?from=${from}`);
      return;
    }
    void sendEvent("credits_warning_topup_click", { level: notice.level, cycle: notice.cycle, source: "button" });
    show(null);
    // Чат, студии и склейка открывают окно пакетов на месте — после оплаты человек там же.
    if (requestTopUp()) return;
    router.push(`${isStudio(pathname) ? "/pricing/studio" : "/pricing"}?from=${from}`);
  };

  const text = first
    ? t("low_balance.first_text", {
        defaultValue:
          "Вы уже попробовали возможности EsAI. Пополните баланс и продолжайте создавать изображения, видео и мультфильмы с помощью ИИ.",
      })
    : urgent
      ? t("low_balance.urgent_text", {
          defaultValue: "У вас осталось совсем немного кредитов! Пополните баланс и продолжайте создавать контент с EsAI.",
        })
      : t("low_balance.soft_text", {
          defaultValue:
            "Ваш баланс постепенно заканчивается. Пополните счёт, чтобы продолжить создавать видео, мультфильмы и изображения без перерыва.",
        });
  const cta = first
    ? t("low_balance.first_cta", { defaultValue: "Посмотреть тарифы" })
    : urgent
      ? t("low_balance.urgent_cta", { defaultValue: "Выбрать тариф" })
      : t("low_balance.soft_cta", { defaultValue: "Пополнить баланс" });
  const strong = urgent || first;

  return (
    <div className="pointer-events-none fixed inset-x-0 top-[calc(3.5rem_+_env(safe-area-inset-top,0px)_+_0.5rem)] z-[1150] flex justify-center px-3 sm:justify-end sm:px-4">
      <div
        role={urgent ? "alert" : "status"}
        aria-live={urgent ? "assertive" : "polite"}
        data-credit-notice={first ? "first" : String(notice.level)}
        className={`pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-2xl bg-surface p-3.5 shadow-lg ${
          strong ? "border-2 border-accent shadow-accent/20" : "border border-border"
        }`}
      >
        <span
          aria-hidden
          className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl ${
            strong ? "bg-accent text-on-accent" : "bg-accent/15 text-accent-strong"
          }`}
        >
          {first ? <FiGift /> : urgent ? <FiAlertTriangle /> : <FiZap />}
        </span>
        <div className="min-w-0 flex-1">
          <p className={`text-sm leading-snug text-foreground ${strong ? "font-semibold" : ""}`}>{text}</p>
          <button
            type="button"
            onClick={onCta}
            className={`mt-2.5 inline-flex cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-semibold transition-colors ${
              strong
                ? "bg-accent text-on-accent hover:bg-accent-strong"
                : "border border-accent/60 text-accent-strong hover:bg-accent/10"
            }`}
          >
            {cta}
          </button>
        </div>
        <button
          type="button"
          onClick={close}
          aria-label={t("low_balance.close", { defaultValue: "Закрыть" })}
          className="-mr-1 -mt-1 cursor-pointer p-1 text-lg leading-none text-muted-2 hover:text-foreground"
        >
          <FiX />
        </button>
      </div>
    </div>
  );
}
