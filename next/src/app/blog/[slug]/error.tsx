"use client";

import { useEffect, useSyncExternalStore } from "react";
import Link from "next/link";
import SeoShell from "@/components/seo/SeoShell";
import { BLOG_TEXT, blogHref, htmlLang, parseBlogLang, type BlogLang } from "@/lib/blog/lang";

// Статья не загрузилась из-за сбоя API (лимит, перезапуск сервера, обрыв) — это не
// «статьи нет» (тем занимается not-found.tsx). Своя страница на языке сайта с кнопкой
// «Обновить» вместо английской заглушки Next; поисковикам noindex здесь не ставится,
// и живая статья не выпадает из выдачи из-за минутного сбоя.

function siteLang(): BlogLang {
  const lang = document.documentElement.lang;
  return lang === "ky" ? "kg" : lang === "en" ? "en" : "ru";
}

/** ?lang= из адреса статьи: явно выбранный язык важнее языка сайта. */
function queryLang(): BlogLang | null {
  return parseBlogLang(new URLSearchParams(window.location.search).get("lang"));
}

const subscribe = () => () => {};

export default function ArticleError({ error }: { error: Error & { digest?: string }; reset: () => void }) {
  const site = useSyncExternalStore(subscribe, siteLang, (): BlogLang => "ru");
  const forced = useSyncExternalStore(subscribe, queryLang, (): BlogLang | null => null);
  const lang = forced || site;
  const t = BLOG_TEXT[lang];

  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <SeoShell lang={lang}>
      <section className="py-16 sm:py-24 text-center" lang={htmlLang(lang)} role="alert">
        <h1 className="text-3xl sm:text-4xl font-bold leading-tight">{t.errorTitle}</h1>
        <p className="mx-auto mt-4 max-w-md text-muted">{t.errorText}</p>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center rounded-full bg-accent text-on-accent font-semibold px-6 py-3 hover:bg-accent-strong transition-colors"
          >
            {t.errorRetry}
          </button>
          <Link
            href={blogHref("", lang, Boolean(forced))}
            className="inline-flex items-center rounded-full border border-border px-6 py-3 text-sm font-medium text-muted hover:text-foreground transition-colors"
          >
            {t.notFoundBack}
          </Link>
        </div>
      </section>
    </SeoShell>
  );
}
