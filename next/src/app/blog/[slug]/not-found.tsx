import Link from "next/link";
import SeoShell from "@/components/seo/SeoShell";
import { BLOG_TEXT, blogHref, htmlLang } from "@/lib/blog/lang";
import { blogLangFromRequest, requestQueryLang } from "@/lib/blog/serverLang";

// Статьи нет или её сняли с публикации: своя страница на языке посетителя (?lang= из
// адреса, cookie языка сайта или язык браузера) вместо английской заглушки Next «This
// page could not be found». Код ответа и noindex для поисковиков Next ставит сам.
export default async function ArticleNotFound() {
  const { lang, explicit } = await blogLangFromRequest(await requestQueryLang());
  const t = BLOG_TEXT[lang];
  return (
    <SeoShell lang={lang}>
      <section className="py-16 sm:py-24 text-center" lang={htmlLang(lang)}>
        <p className="text-sm font-semibold tracking-widest text-muted">404</p>
        <h1 className="mt-3 text-3xl sm:text-4xl font-bold leading-tight">{t.notFoundTitle}</h1>
        <p className="mx-auto mt-4 max-w-md text-muted">{t.notFoundText}</p>
        <Link
          href={blogHref("", lang, explicit)}
          className="mt-8 inline-flex items-center rounded-full bg-accent text-on-accent font-semibold px-6 py-3 hover:bg-accent-strong transition-colors"
        >
          {t.notFoundBack}
        </Link>
      </section>
    </SeoShell>
  );
}
