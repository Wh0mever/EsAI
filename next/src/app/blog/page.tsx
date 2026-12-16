import type { Metadata } from "next";
import Link from "next/link";
import { CHAT_PATH } from "@/lib/nav/paths";
import SeoShell from "@/components/seo/SeoShell";
import { SITE_NAME, absoluteUrl, OG_IMAGE_META } from "@/lib/seo/site";
import { breadcrumbJsonLd, jsonLdScript } from "@/lib/seo/jsonLd";
import {
  getArticles,
  getSiteSettings,
  articleCover,
  articleDate,
  type Article,
} from "@/lib/content";
import {
  BLOG_LANGS,
  BLOG_TEXT,
  articleLangView,
  blogHref,
  formatBlogDate,
  INDEXED_BLOG_LANGS,
  hreflangMap,
  htmlLang,
  isIndexedBlogLang,
  langUrl,
  type BlogLang,
} from "@/lib/blog/lang";
import { blogLangFromRequest } from "@/lib/blog/serverLang";

// Revalidate the list periodically; the underlying fetches are cached with ISR.
export const revalidate = 300;

type Search = { lang?: string | string[] };

function toAbs(url: string): string {
  if (!url) return "";
  if (/^https?:\/\//i.test(url)) return url;
  return absoluteUrl(url);
}

// Список на языке посетителя (Fara 09.12.2026): подписи, заголовки и анонсы
// переведённых статей; ?lang= в адресе — явный выбор языка (переключатель, hreflang).
export async function generateMetadata(
  { searchParams }: { searchParams: Promise<Search> }
): Promise<Metadata> {
  const { lang } = await blogLangFromRequest((await searchParams)?.lang);
  const t = BLOG_TEXT[lang];
  // Адрес версии на языке страницы, даже если язык выбран браузером или cookie.
  const canonical = langUrl("/blog", lang);
  return {
    title: t.listMetaTitle,
    description: t.listMetaDescription,
    alternates: { canonical: absoluteUrl(canonical), languages: hreflangMap("/blog", INDEXED_BLOG_LANGS) },
    // Английская версия списка — для читателей, не для поиска (SEO 17.12.2026).
    ...(isIndexedBlogLang(lang) ? {} : { robots: { index: false, follow: true } }),
    openGraph: {
      title: t.listMetaTitle,
      description: t.listMetaDescription,
      url: absoluteUrl(canonical),
      siteName: SITE_NAME,
      type: "website",
      // openGraph страницы заменяет корневой целиком — картинку сайта указываем сами.
      images: [OG_IMAGE_META],
    },
  };
}

function ArticleCard({ a, lang, explicit }: { a: Article; lang: BlogLang; explicit: boolean }) {
  const view = articleLangView(a, lang);
  const t = BLOG_TEXT[lang];
  const cover = toAbs(articleCover(a));
  const date = formatBlogDate(articleDate(a), lang);
  const title = view.title || a.slug;
  return (
    <Link
      href={blogHref(a.slug, lang, explicit)}
      className="group flex flex-col rounded-2xl border border-border bg-surface overflow-hidden hover:border-accent/60 transition-colors"
    >
      {cover ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={cover}
          alt={title}
          className="w-full aspect-[16/9] object-cover"
          loading="lazy"
        />
      ) : (
        <div className="w-full aspect-[16/9] bg-surface-2 grid place-items-center">
          <img src="/esai-mark.svg" alt={SITE_NAME} className="h-10 opacity-50" />
        </div>
      )}
      <div className="flex flex-col gap-2 p-5" lang={htmlLang(view.lang)}>
        <h2 className="text-lg font-bold leading-snug group-hover:text-accent-strong transition-colors">
          {title}
        </h2>
        {view.excerpt && <p className="text-sm text-muted leading-relaxed line-clamp-3">{view.excerpt}</p>}
        <p className="text-xs text-muted-2 mt-1 flex items-center gap-2" lang={htmlLang(lang)}>
          {date && <span>{date}</span>}
          {view.fallback && (
            <span
              title={t.onlyRussianShort}
              className="rounded-full border border-border px-1.5 py-px text-[10px] font-semibold tracking-wide"
            >
              RU<span className="sr-only"> — {t.onlyRussianShort}</span>
            </span>
          )}
        </p>
      </div>
    </Link>
  );
}

export default async function BlogListPage({ searchParams }: { searchParams: Promise<Search> }) {
  // Fetch list + settings in parallel; both are best-effort.
  const [articles, settings, { lang, explicit }] = await Promise.all([
    getArticles(),
    getSiteSettings(),
    searchParams.then((sp) => blogLangFromRequest(sp?.lang)),
  ]);
  const t = BLOG_TEXT[lang];

  const breadcrumb = breadcrumbJsonLd([
    { name: t.home, url: "/" },
    { name: t.blog, url: langUrl("/blog", lang) },
  ]);

  return (
    <SeoShell
      settings={settings}
      lang={lang}
      langLinks={BLOG_LANGS.map((l) => ({ lang: l, href: `/blog?lang=${l}`, active: l === lang }))}
    >
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLdScript(breadcrumb) }}
      />

      <div lang={htmlLang(lang)}>
        <nav aria-label={t.breadcrumbs} className="text-sm text-muted mb-6">
          <ol className="flex flex-wrap items-center gap-1">
            <li><Link href="/" className="hover:text-foreground">{t.home}</Link></li>
            <li aria-hidden>/</li>
            <li className="text-foreground">{t.blog}</li>
          </ol>
        </nav>

        <header className="mb-8">
          <h1 className="text-3xl sm:text-4xl font-bold leading-tight">{t.listTitle}</h1>
          <p className="mt-3 text-base sm:text-lg text-muted leading-relaxed">{t.listLead}</p>
        </header>

        {articles.length === 0 ? (
          <div className="rounded-2xl border border-border bg-surface p-10 text-center text-muted">
            <p>{t.empty}</p>
            <Link
              href={CHAT_PATH}
              className="mt-4 inline-flex items-center rounded-full bg-accent text-on-accent font-semibold px-6 py-3 hover:bg-accent-strong transition-colors"
            >
              {t.openChat}
            </Link>
          </div>
        ) : (
          <div className="grid sm:grid-cols-2 gap-5">
            {articles.map((a) => (
              <ArticleCard key={String(a.id ?? a.slug)} a={a} lang={lang} explicit={explicit} />
            ))}
          </div>
        )}
      </div>
    </SeoShell>
  );
}
