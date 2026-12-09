import { cookies, headers } from "next/headers";
import { localeFromAcceptLanguage } from "@/lib/localeDetect";
import { pickBlogLang, type BlogLang } from "@/lib/blog/lang";

/**
 * Язык страницы блога на сервере: ?lang= из адреса, затем ручной выбор языка
 * на сайте (cookie), затем язык браузера — как в корневом app/layout.tsx.
 */
/**
 * ?lang= адреса там, где searchParams нет (страница «статьи нет»): middleware передаёт
 * строку запроса в заголовке x-esai-search.
 */
export async function requestQueryLang(): Promise<string | null> {
  const hdrs = await headers();
  return new URLSearchParams(hdrs.get("x-esai-search") || "").get("lang");
}

export async function blogLangFromRequest(query?: unknown): Promise<{ lang: BlogLang; explicit: boolean }> {
  const [cookieStore, hdrs] = await Promise.all([cookies(), headers()]);
  return pickBlogLang({
    query,
    manual: cookieStore.get("NEXT_LOCALE_MANUAL")?.value === "1",
    cookieLang: cookieStore.get("NEXT_LOCALE")?.value,
    browserLang: localeFromAcceptLanguage(hdrs.get("accept-language")),
  });
}
