import type { Metadata } from "next";
import { CHAT_PATH } from "@/lib/nav/paths";
import Link from "next/link";
import { notFound } from "next/navigation";
import SeoShell from "@/components/seo/SeoShell";
import ArticleContent from "@/components/blog/ArticleContent";
import ArticleReader from "@/components/blog/ArticleReader";
import ArticleOutline from "@/components/blog/ArticleOutline";
import { SITE_NAME, absoluteUrl, OG_IMAGE, OG_IMAGE_ALT, OG_IMAGE_META } from "@/lib/seo/site";
import { breadcrumbJsonLd, articleJsonLd, jsonLdScript } from "@/lib/seo/jsonLd";
import {
  loadArticle,
  getArticles,
  getSiteSettings,
  articleCover,
  articleDate,
  extractToc,
  type Article,
} from "@/lib/content";
import {
  BLOG_TEXT,
  articleLangView,
  availableLangs,
  blogHref,
  formatBlogDate,
  hreflangMap,
  htmlLang,
  indexedLangs,
  isIndexedBlogLang,
  langUrl,
  type BlogLang,
} from "@/lib/blog/lang";
import { blogLangFromRequest } from "@/lib/blog/serverLang";

type Params = { slug: string };
type Search = { lang?: string | string[] };

export const revalidate = 300;

function toAbs(url: string): string {
  if (!url) return "";
  if (/^https?:\/\//i.test(url)) return url;
  return absoluteUrl(url);
}

// Статья на языке посетителя (Fara 09.12.2026): перевод, если он есть, иначе русская
// версия с пометкой. ?lang= — явный выбор языка: у такой версии свой canonical, а все
// версии связаны hreflang, чтобы поисковики находили английские и кыргызские статьи.
export async function generateMetadata(
  { params, searchParams }: { params: Promise<Params>; searchParams: Promise<Search> }
): Promise<Metadata> {
  const [{ slug }, sp] = await Promise.all([params, searchParams]);
  const [article, { lang }] = await Promise.all([loadArticle(slug), blogLangFromRequest(sp?.lang)]);
  // Статьи нет — страница «не найдена» с noindex. Код ответа при этом 200: корневой
  // app/loading.tsx отдаёт начало страницы раньше, чем статья загрузится (так было и
  // до переводов, проверено на сайте 10.12.2026). Поисковикам хватает noindex.
  if (!article) notFound();

  const view = articleLangView(article, lang);
  const path = `/blog/${article.slug}`;
  // В hreflang — только версии, открытые поисковикам (английская закрыта noindex, SEO 17.12).
  const langs = indexedLangs(availableLangs(article));
  // Адрес той языковой версии, чей текст на странице. Английский текст — адрес ?lang=en,
  // даже когда язык выбран браузером или cookie, а не адресом: иначе canonical и
  // hreflang спорили бы с текстом. Русский (в том числе вместо непереведённой) — без параметра.
  const url = langUrl(path, view.lang);
  const cover = toAbs(articleCover(article));
  // SEO-заголовок часто уже кончается на «| EsAI» — второй раз имя сайта не дописываем.
  const fullTitle = !view.metaTitle
    ? `${BLOG_TEXT[lang].blog} — ${SITE_NAME}`
    : view.metaTitle.toLowerCase().includes(SITE_NAME.toLowerCase())
      ? view.metaTitle
      : `${view.metaTitle} — ${SITE_NAME}`;
  const description = view.metaDescription;

  return {
    title: fullTitle,
    description,
    alternates: {
      canonical: url,
      ...(langs.length > 1 ? { languages: hreflangMap(path, langs) } : {}),
    },
    // Английский машинный перевод читателям доступен, но в поиск не идёт (SEO 17.12.2026).
    ...(isIndexedBlogLang(view.lang) ? {} : { robots: { index: false, follow: true } }),
    openGraph: {
      title: fullTitle,
      description,
      url: absoluteUrl(url),
      siteName: SITE_NAME,
      type: "article",
      locale: { ru: "ru_RU", en: "en_US", kg: "ky_KG" }[view.lang],
      // Без обложки — общая картинка сайта: openGraph страницы заменяет корневой целиком.
      images: cover ? [{ url: cover }] : [OG_IMAGE_META],
    },
    twitter: {
      card: "summary_large_image",
      title: fullTitle,
      description,
      images: cover ? [cover] : [{ url: OG_IMAGE, alt: OG_IMAGE_ALT }],
    },
  };
}

function RelatedArticles({ items, lang, explicit }: { items: Article[]; lang: BlogLang; explicit: boolean }) {
  if (!items.length) return null;
  return (
    <section className="mt-12 pt-8 border-t border-border">
      <h2 className="text-2xl font-bold mb-4">{BLOG_TEXT[lang].related}</h2>
      <div className="grid sm:grid-cols-3 gap-3">
        {items.map((r) => {
          const view = articleLangView(r, lang);
          const date = formatBlogDate(articleDate(r), lang);
          return (
            <Link
              key={String(r.id ?? r.slug)}
              href={blogHref(r.slug, lang, explicit)}
              className="rounded-xl border border-border bg-surface p-4 hover:border-accent/60 transition-colors"
            >
              <span className="block font-semibold leading-snug line-clamp-2" lang={htmlLang(view.lang)}>
                {view.title || r.slug}
              </span>
              {date && <span className="block text-xs text-muted mt-1">{date}</span>}
            </Link>
          );
        })}
      </div>
    </section>
  );
}

export default async function ArticlePage(
  { params, searchParams }: { params: Promise<Params>; searchParams: Promise<Search> }
) {
  const [{ slug }, sp] = await Promise.all([params, searchParams]);

  // Fetch the article, the full list (for related), settings and the language in parallel.
  // loadArticle: null — статьи нет (404), сбой API — исключение (500), а не ложный 404.
  const [article, all, settings, { lang, explicit }] = await Promise.all([
    loadArticle(slug),
    getArticles(),
    getSiteSettings(),
    blogLangFromRequest(sp?.lang),
  ]);

  if (!article) notFound();

  const t = BLOG_TEXT[lang];
  const view = articleLangView(article, lang);
  const title = view.title || article.slug;
  const cover = toAbs(articleCover(article));
  const dateIso = articleDate(article);
  const dateLabel = formatBlogDate(dateIso, lang);
  const body = view.body;
  const toc = extractToc(body);

  // Похожие: сначала те, что есть на языке посетителя.
  const others = all.filter((a) => a.slug && a.slug !== article.slug);
  const related = [
    ...others.filter((a) => !articleLangView(a, lang).fallback),
    ...others.filter((a) => articleLangView(a, lang).fallback),
  ].slice(0, 3);

  const path = `/blog/${article.slug}`;
  // Адрес показанной языковой версии — тот же, что canonical в generateMetadata.
  const url = langUrl(path, view.lang);
  const breadcrumb = breadcrumbJsonLd([
    { name: t.home, url: "/" },
    { name: t.blog, url: langUrl("/blog", lang) },
    { name: title, url },
  ]);
  const articleLd = articleJsonLd({
    title,
    description: view.metaDescription,
    url,
    image: cover || undefined,
    author: article.author,
    datePublished: dateIso || undefined,
    dateModified: (article.updated_at || "").toString() || dateIso || undefined,
    inLanguage: htmlLang(view.lang),
  });
  const langs = availableLangs(article);

  return (
    <SeoShell
      settings={settings}
      lang={lang}
      langLinks={langs.map((l) => ({ lang: l, href: `${path}?lang=${l}`, active: l === view.lang }))}
    >
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLdScript(breadcrumb) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLdScript(articleLd) }}
      />

      <nav aria-label={t.breadcrumbs} className="text-sm text-muted mb-6" lang={htmlLang(lang)}>
        <ol className="flex flex-wrap items-center gap-1">
          <li><Link href="/" className="hover:text-foreground">{t.home}</Link></li>
          <li aria-hidden>/</li>
          <li><Link href={blogHref("", lang, explicit)} className="hover:text-foreground">{t.blog}</Link></li>
          <li aria-hidden>/</li>
          <li className="text-foreground truncate max-w-[12rem]" lang={htmlLang(view.lang)}>{title}</li>
        </ol>
      </nav>

      <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_16rem] lg:gap-10 lg:items-start">
        <article className="min-w-0" lang={htmlLang(view.lang)}>
          {view.fallback && t.onlyRussian && (
            <p
              lang={htmlLang(lang)}
              className="mb-6 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted"
            >
              {t.onlyRussian}
            </p>
          )}

          <header className="mb-6">
            <h1 className="text-3xl sm:text-4xl font-bold leading-tight">{title}</h1>
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
              {article.author && <span>{article.author}</span>}
              {article.author && dateLabel && <span aria-hidden>·</span>}
              {dateLabel && <time dateTime={dateIso} lang={htmlLang(lang)}>{dateLabel}</time>}
            </div>
          </header>

          {cover && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={cover}
              alt={title}
              className="w-full rounded-2xl border border-border mb-8 object-cover"
            />
          )}

          {/* Mobile / tablet inline TOC — hidden on lg where the sticky outline takes over. */}
          {toc.length > 1 && (
            <nav
              aria-label={t.tocAria}
              className="mb-8 rounded-2xl border border-border bg-surface p-5 lg:hidden"
            >
              <p className="text-sm font-semibold text-muted mb-2" lang={htmlLang(lang)}>{t.toc}</p>
              <ul className="space-y-1.5 text-sm">
                {toc.map((it) => (
                  <li key={it.id} className={it.level === 3 ? "pl-4" : ""}>
                    <a href={`#${it.id}`} className="text-accent-strong hover:underline underline-offset-2">
                      {it.text}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
          )}

          {body ? (
            <ArticleReader>
              <ArticleContent content={body} />
            </ArticleReader>
          ) : (
            <p className="text-muted" lang={htmlLang(lang)}>{t.unavailable}</p>
          )}

          <section className="mt-12 rounded-2xl border border-border bg-accent-soft p-6 text-center" lang={htmlLang(lang)}>
            <h2 className="text-xl font-bold mb-2">{t.ctaTitle}</h2>
            <p className="text-sm text-muted mb-4">{t.ctaText}</p>
            <Link
              href={CHAT_PATH}
              className="inline-flex items-center rounded-full bg-accent text-on-accent font-semibold px-6 py-3 hover:bg-accent-strong transition-colors"
            >
              {t.openChat}
            </Link>
          </section>

          <div lang={htmlLang(lang)}>
            <RelatedArticles items={related} lang={lang} explicit={explicit} />
          </div>
        </article>

        {/* Desktop sticky outline — second grid column, hidden below lg so nothing overlaps on mobile. */}
        <aside className="hidden lg:block sticky top-24 self-start max-h-[calc(100vh-7rem)] overflow-y-auto">
          <ArticleOutline items={toc} label={t.toc} ariaLabel={t.tocAria} />
        </aside>
      </div>
    </SeoShell>
  );
}
