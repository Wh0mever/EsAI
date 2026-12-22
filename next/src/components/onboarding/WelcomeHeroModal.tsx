"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { FiArrowRight, FiGift, FiMessageCircle, FiVideo, FiX } from "react-icons/fi";
import { IoColorPaletteOutline } from "react-icons/io5";
import { PiFilmSlateBold } from "react-icons/pi";
import EsaiLogo from "@/components/brand/EsaiLogo";
import { CREATIVE_NAV, VSTUDIO_NAV } from "@/lib/nav/menu";
import { CHAT_PATH, CREATIVE_PATH } from "@/lib/nav/paths";
import { fetchData } from "@/tools/fetchData";
import { trackFunnel } from "@/tools/funnel";
import { clearWelcome } from "./welcomeFlag";

/** Куда ведёт главная кнопка: Мультстудия сразу у героев, с подсказкой «загрузите фото». */
export const WELCOME_STUDIO_HREF = "/studio?start=hero";

/** Сколько окно должно пробыть на экране, чтобы больше не показываться. */
const SEEN_MS = 3000;

type Target = "hero" | "chat" | "creative" | "video" | "later" | "close";

/** Ответ cartoon/start: цена «Посмотреть героя в сцене» и есть ли у человека свой герой. */
export type WelcomeStart = { tryon_credits?: unknown; own_hero?: unknown };

const priceOf = (start: WelcomeStart | null | undefined): number | null => {
  const p = Number(start?.tryon_credits);
  return Number.isFinite(p) && p > 0 ? Math.round(p) : null;
};

const FOCUSABLE = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Приветственное окно после первой регистрации — по ТЗ и макету Fara
 * (05.12.2026): цель — первая генерация. Главное действие одно и яркое
 * («Создать героя»), остальные разделы — спокойными карточками, «Позже» — текстом.
 *
 * Цифры не вписаны руками: сколько кредитов на счету — из профиля, сколько стоит
 * «Посмотреть героя в сцене» — из студии (cartoon/start). Пока ответа нет, текст
 * без цифры: обещать сумму, которой у человека нет, нельзя даже на мгновение.
 *
 * start — ответ cartoon/start, если он пришёл до показа окна (WelcomeGate). Героя уже
 * загрузили гостем (own_hero) — окно не зовёт загрузить фото снова, а ведёт к герою.
 */
export default function WelcomeHeroModal({ start = null, onClose }: { start?: WelcomeStart | null; onClose: () => void }) {
  const { t } = useTranslation("common");
  const titleId = useId();
  const textId = useId();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const ctaRef = useRef<HTMLAnchorElement | null>(null);
  const [balance, setBalance] = useState<number | null>(null);
  const [price, setPrice] = useState<number | null>(() => priceOf(start));
  const heroReady = start?.own_hero === true;

  // Цифры: баланс человека и цена примерки — параллельно, без них окно тоже работает.
  useEffect(() => {
    let alive = true;
    void (async () => {
      const [profile, late] = await Promise.all([
        fetchData<{ user?: { token_balance?: unknown }; token_balance?: unknown }>("users/profile/", "GET", null, true),
        // Обычно ответ уже пришёл вместе с окном; нет — досылаем цену, когда придёт.
        start ? null : fetchData<WelcomeStart>("cartoon/start/", "GET", null, true),
      ]);
      if (!alive) return;
      const b = Number(profile?.data?.user?.token_balance ?? profile?.data?.token_balance);
      if (profile?.ok && Number.isFinite(b)) setBalance(Math.floor(b));
      if (late?.ok) setPrice(priceOf(late.data));
    })();
    return () => {
      alive = false;
    };
  }, [start]);

  // Показ — шаг воронки: по нему видно, сколько новых людей окно вообще увидели.
  useEffect(() => {
    trackFunnel("welcome_shown");
    // Мелькнуло на уходе со страницы — человек его не прочёл: флаг пока не снимаем.
    const seen = window.setTimeout(clearWelcome, SEEN_MS);
    return () => window.clearTimeout(seen);
  }, []);

  // Страница под окном не прокручивается; фокус — на главной кнопке, после закрытия — обратно.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    ctaRef.current?.focus({ preventScroll: true });
    return () => {
      document.body.style.overflow = prevOverflow;
      before?.focus?.({ preventScroll: true });
    };
  }, []);

  const close = (target: Target) => {
    trackFunnel("welcome_pick", { target });
    onClose();
  };

  // Escape закрывает, Tab не уходит из окна на страницу под ним.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        trackFunnel("welcome_pick", { target: "close" });
        onClose();
        return;
      }
      if (e.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;
      const items = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !panel.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !panel.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const extras: { key: Target; href: string; icon: ReactNode; tone: string; title: string; text: string }[] = [
    {
      key: "chat",
      href: CHAT_PATH,
      icon: <FiMessageCircle aria-hidden />,
      tone: "bg-violet-500/15 text-violet-500 dark:text-violet-300",
      title: t("welcome.chat_title", { defaultValue: "Поговори с ИИ" }),
      text: t("welcome.chat_text", { defaultValue: "Попробуй ChatGPT, Claude или Gemini." }),
    },
    ...(CREATIVE_NAV
      ? [
          {
            key: "creative" as const,
            href: CREATIVE_PATH,
            icon: <IoColorPaletteOutline aria-hidden />,
            tone: "bg-teal-500/15 text-teal-600 dark:text-teal-300",
            title: t("welcome.creative_title", { defaultValue: "Исследуй Creative Studio" }),
            text: t("welcome.creative_text", { defaultValue: "15 инструментов для творчества." }),
          },
        ]
      : []),
    ...(VSTUDIO_NAV
      ? [
          {
            key: "video" as const,
            href: "/video-studio",
            icon: <FiVideo aria-hidden />,
            tone: "bg-sky-500/15 text-sky-600 dark:text-sky-300",
            title: t("welcome.video_title", { defaultValue: "Попробуй Video Studio" }),
            text: t("welcome.video_text", { defaultValue: "Видео по описанию или фото." }),
          },
        ]
      : []),
  ];

  const credits = balance != null && balance > 0 ? balance : null;

  return createPortal(
    <div
      className="fixed inset-0 z-[1100] flex items-end justify-center bg-black/75 backdrop-blur-[2px] sm:items-center sm:p-4"
      onClick={() => close("close")}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
        onClick={(e) => e.stopPropagation()}
        className="relative flex max-h-[94dvh] w-full max-w-[460px] flex-col overflow-y-auto overscroll-contain rounded-t-3xl border border-border bg-surface px-4 pb-4 pt-4 shadow-2xl sm:rounded-3xl sm:px-6 sm:pb-5 sm:pt-5 [&>*]:shrink-0"
      >
        <div className="flex items-center justify-between">
          <EsaiLogo className="h-7 w-auto" />
          <button
            type="button"
            onClick={() => close("close")}
            aria-label={t("welcome.close", { defaultValue: "Закрыть" })}
            className="-mr-1 grid h-10 w-10 place-items-center rounded-full text-xl text-muted transition-colors hover:bg-surface-2 hover:text-foreground"
          >
            <FiX aria-hidden />
          </button>
        </div>

        {/* Высота пилюли занята сразу: цифра приходит позже, и текст под ней не прыгает. */}
        <div className="mt-2 flex min-h-8 justify-center">
          {credits != null && (
            <p className="inline-flex items-center gap-2 rounded-full bg-accent px-3.5 py-1.5 text-[13px] font-semibold leading-tight text-on-accent shadow-sm">
              <FiGift aria-hidden className="shrink-0" />
              {t("welcome.badge", { count: credits, defaultValue: "Твои первые {{count}} кредитов уже на счету!" })}
            </p>
          )}
        </div>

        <h2 id={titleId} className="text-balance pt-3 text-center text-2xl font-extrabold leading-tight text-foreground sm:text-[28px]">
          {t("welcome.title_v2", { defaultValue: "Добро пожаловать в EsAI!" })}
        </h2>

        {/* Пример превращения: фото → мультяшный герой (картинка из макета клиента).
            На низком экране картинка ниже и обрезается по краям, а не сплющивается:
            окно прокручивается, главная кнопка остаётся на первом экране. */}
        <div className="mt-4 overflow-hidden rounded-2xl border border-border/60 bg-surface-2">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/images/welcome/hero-700.webp"
            alt={t("welcome.image_alt", { defaultValue: "Фото девушки и она же — мультяшный герой" })}
            width={699}
            height={295}
            decoding="async"
            className="block aspect-[699/295] h-auto max-h-[24dvh] w-full object-cover"
          />
        </div>

        <div className="mt-4 flex items-start gap-3">
          <span aria-hidden className="mt-0.5 grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-accent/15 text-2xl text-accent-strong">
            <PiFilmSlateBold />
          </span>
          <div className="min-w-0">
            <p className="text-lg font-bold leading-snug text-foreground sm:text-xl">
              {heroReady
                ? t("welcome.hero_ready_title", { defaultValue: "Твой герой уже ждёт!" })
                : t("welcome.hero_title", { defaultValue: "Давай создадим твоего героя!" })}
            </p>
            <p id={textId} className="mt-1 text-sm leading-relaxed text-muted">
              {heroReady
                ? t("welcome.hero_ready_text", {
                    defaultValue: "Твоё фото сохранилось в Мультстудии. Выбери сцену и посмотри, как герой будет в ней выглядеть.",
                  })
                : t("welcome.hero_text", {
                    defaultValue: "Загрузи фото себя, друга или питомца и примерь его в любой сцене Мультстудии.",
                  })}
            </p>
          </div>
        </div>

        <Link
          ref={ctaRef}
          href={WELCOME_STUDIO_HREF}
          onClick={() => close("hero")}
          className="mt-4 inline-flex min-h-[52px] items-center justify-center gap-2 rounded-2xl bg-accent px-5 py-3 text-center text-base font-bold text-on-accent shadow-[0_8px_24px_-8px_rgba(245,197,24,0.65)] transition-colors hover:bg-accent-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
        >
          {heroReady
            ? price != null
              ? t("studio_ui.try_on_price", { credits: price })
              : t("studio_ui.try_on")
            : price != null
              ? t("welcome.cta_price", { count: price, defaultValue: "Создать героя · {{count}} кредитов" })
              : t("welcome.cta_plain", { defaultValue: "Создать героя" })}
          <FiArrowRight aria-hidden className="shrink-0" />
        </Link>

        <ul className={`mt-3 grid gap-2 ${extras.length === 3 ? "sm:grid-cols-3" : extras.length === 2 ? "sm:grid-cols-2" : ""}`}>
          {extras.map((x) => (
            <li key={x.key} className="flex">
              <Link
                href={x.href}
                onClick={() => close(x.key)}
                className="group flex w-full items-center gap-3 rounded-2xl border border-border bg-surface-2/60 p-3 text-left transition-colors hover:border-accent/50 hover:bg-surface-2 sm:flex-col sm:items-start sm:gap-2"
              >
                <span aria-hidden className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl text-lg ${x.tone}`}>
                  {x.icon}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-semibold leading-tight text-foreground">{x.title}</span>
                  <span className="mt-0.5 block text-xs leading-snug text-muted">{x.text}</span>
                </span>
                <FiArrowRight aria-hidden className="shrink-0 text-accent-strong transition-transform group-hover:translate-x-0.5 sm:hidden" />
              </Link>
            </li>
          ))}
        </ul>

        <button
          type="button"
          onClick={() => close("later")}
          className="mx-auto mt-2 min-h-11 rounded-full px-6 text-sm font-medium text-muted transition-colors hover:text-foreground"
        >
          {t("welcome.later", { defaultValue: "Позже" })}
        </button>
      </div>
    </div>,
    document.body,
  );
}
