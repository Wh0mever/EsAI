import Link from "next/link";
import { CHAT_PATH } from "@/lib/nav/paths";
import type { ReactNode } from "react";
import { SITE_NAME } from "@/lib/seo/site";
import type { SiteSettings } from "@/lib/content";
import EsaiLogo from "@/components/brand/EsaiLogo";
import { BLOG_TEXT, htmlLang, type BlogLang } from "@/lib/blog/lang";

/** Переключатель языка статьи в шапке блога: ссылки на языковые версии. */
export type SeoLangLink = { lang: BlogLang; href: string; active: boolean };

/**
 * SeoShell — lightweight, server-rendered wrapper for SEO landing pages
 * (/model/*, /ai/*, /blog/*). Header with the EsAI logo + "Open in chat" link,
 * the page content, and a minimal footer. Uses the existing brand CSS variables
 * so it follows the dark/light theme automatically.
 *
 * `settings` is optional dynamic contact data (from /api/content/site-settings/).
 * When present, contact links are rendered in the footer; otherwise the footer
 * falls back to the static nav only.
 *
 * `lang` — язык подписей шапки и подвала (блог на en/kg; остальные страницы — ru).
 * `langLinks` — переключатель языка статьи (только блог).
 */
export default function SeoShell({
  children,
  settings,
  lang = "ru",
  langLinks,
}: {
  children: ReactNode;
  settings?: SiteSettings | null;
  lang?: BlogLang;
  langLinks?: SeoLangLink[];
}) {
  const year = new Date().getFullYear();
  const t = BLOG_TEXT[lang];
  return (
    <div lang={htmlLang(lang)} className="min-h-[100dvh] flex flex-col bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-background/80 backdrop-blur pt-[env(safe-area-inset-top,0px)]">
        <div className="mx-auto max-w-4xl w-full px-4 h-14 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2" aria-label={SITE_NAME}>
            <EsaiLogo className="h-6 w-auto" />
          </Link>
          <div className="flex items-center gap-3">
            {langLinks && langLinks.length > 1 && (
              <nav aria-label={t.langSwitch} className="flex items-center rounded-full border border-border p-0.5 text-xs font-semibold">
                {langLinks.map((l) => (
                  <Link
                    key={l.lang}
                    href={l.href}
                    hrefLang={htmlLang(l.lang)}
                    lang={htmlLang(l.lang)}
                    aria-current={l.active ? "true" : undefined}
                    className={`rounded-full px-2.5 py-1 uppercase transition-colors ${
                      l.active ? "bg-surface-2 text-foreground" : "text-muted hover:text-foreground"
                    }`}
                  >
                    {l.lang}
                    {/* Название языка — после видимого кода: голосовое управление находит
                        ссылку по тому, что написано на ней (WCAG 2.5.3). */}
                    <span className="sr-only normal-case"> {BLOG_TEXT[l.lang].langName}</span>
                  </Link>
                ))}
              </nav>
            )}
            <Link
              href={CHAT_PATH}
              className="inline-flex items-center rounded-full bg-accent text-on-accent text-sm font-semibold px-4 py-2 hover:bg-accent-strong transition-colors"
            >
              {t.openChat}
            </Link>
          </div>
        </div>
      </header>

      <main className="flex-1 mx-auto max-w-4xl w-full px-4 py-8 sm:py-10">{children}</main>

      <footer className="border-t border-border">
        <div className="mx-auto max-w-4xl w-full px-4 py-6 flex flex-col sm:flex-row items-center justify-between gap-3 text-sm text-muted">
          <div className="flex items-center gap-2">
            <img src="/esai-mark.svg" alt={SITE_NAME} className="h-5" />
            <span>© {year} {SITE_NAME}</span>
          </div>
          <nav className="flex items-center gap-4">
            <Link href={CHAT_PATH} className="hover:text-foreground transition-colors">{t.navChat}</Link>
            <Link href="/pricing" className="hover:text-foreground transition-colors">{t.navPricing}</Link>
            <Link href="/blog" className="hover:text-foreground transition-colors">{t.navBlog}</Link>
          </nav>
        </div>
        {settings && (settings.email || settings.phone || settings.address) && (
          <div className="mx-auto max-w-4xl w-full px-4 pb-6 -mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-2">
            {settings.email && (
              <a href={`mailto:${settings.email}`} className="hover:text-foreground transition-colors">
                {settings.email}
              </a>
            )}
            {settings.phone && (
              <a href={`tel:${settings.phone}`} className="hover:text-foreground transition-colors">
                {settings.phone}
              </a>
            )}
            {settings.address && <span>{settings.address}</span>}
          </div>
        )}
      </footer>
    </div>
  );
}
