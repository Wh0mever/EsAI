import type { MetadataRoute } from "next";
import { SITE_URL } from "@/lib/seo/site";
import { SEO_MODELS } from "@/lib/seo/models";
import { SEO_FUNCTIONS } from "@/lib/seo/functions";
import { getArticles, articleDate } from "@/lib/content";
import { INDEXED_BLOG_LANGS, availableLangs, hreflangMap, indexedLangs, langUrl } from "@/lib/blog/lang";
import { CREATIVE_TOOLS } from "@/lib/creative/tools";

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const now = new Date();

  const home: MetadataRoute.Sitemap = [
    {
      url: `${SITE_URL}/`,
      lastModified: now,
      changeFrequency: "daily",
      priority: 1,
    },
  ];

  const creativeOpen = process.env.NEXT_PUBLIC_CREATIVE_NAV === "1";

  const staticPages: MetadataRoute.Sitemap = [
    // Чат — на своём адресе: с этапа A6 «/» — хаб платформы.
    { path: "/chat", priority: 0.9 },
    // Страница под запросы «чат гпт / джипити / чачи пити кыргызча» (SEO 17.12.2026).
    { path: "/chatgpt-kyrgyzcha", priority: 0.9 },
    // Creative Studio и её 15 инструментов — в карте вместе с пунктом меню (флаг
    // сборки), как видеостудия. Пока флаг выключен, страницы закрыты noindex.
    ...(creativeOpen
      ? [
          { path: "/creative", priority: 0.8 },
          ...CREATIVE_TOOLS.map((t) => ({ path: `/creative/${t.id}`, priority: 0.6 })),
        ]
      : []),
    // Студия — флагманский раздел со своим SEO-заголовком; её в карте не было.
    { path: "/studio", priority: 0.9 },
    // Видеостудия попадает в карту вместе с пунктом меню: пока она открыта
    // только сотрудникам (VSTUDIO_MODE=staff), страница — лишь «скоро откроется».
    // Проекты /video-studio/<uid> — личные, их в карте нет (и robots их закрывает).
    ...(process.env.NEXT_PUBLIC_VSTUDIO_NAV === "1" ? [{ path: "/video-studio", priority: 0.8 }] : []),
    // Склейка видео — бесплатное направление рядом со студиями (главная, меню, превью ссылок).
    { path: "/merge", priority: 0.8 },
    // EsAI Академия — каталог курсов авторов. Страницы ?page=N в карту не кладём:
    // их находят по ссылкам каталога, у каждой свой canonical.
    { path: "/academy", priority: 0.7 },
    // Цены мультстудии — отдельная открытая страница, в карте её не было.
    { path: "/pricing/studio", priority: 0.6 },
    { path: "/models", priority: 0.8 },
    { path: "/pricing", priority: 0.7 },
    { path: "/blog", priority: 0.6 },
    { path: "/faq", priority: 0.5 },
    { path: "/referral", priority: 0.4 },
    // Программа Creators — в карте вместе с пунктом меню: пока она открыта только
    // сотрудникам, страница отвечает посетителю «программа недоступна».
    ...(process.env.NEXT_PUBLIC_CREATORS_NAV === "1" ? [{ path: "/creators", priority: 0.6 }] : []),
    { path: "/about", priority: 0.4 },
    { path: "/contact-us", priority: 0.3 },
  ].map(({ path, priority }) => ({
    url: `${SITE_URL}${path}`,
    lastModified: now,
    changeFrequency: "weekly" as const,
    priority,
    // Блог на трёх языках (Fara 09.12.2026): версии списка — /blog?lang=en|kg.
    ...(path === "/blog" ? { alternates: { languages: absoluteLanguages(hreflangMap("/blog", INDEXED_BLOG_LANGS)) } } : {}),
  }));

  // Кыргызская версия списка блога — своей записью карты, с теми же hreflang-связями,
  // что у /blog (одних ссылок xhtml:link поисковикам мало). Английской в карте нет:
  // она закрыта noindex (SEO 17.12.2026, см. INDEXED_BLOG_LANGS).
  const blogLangPages: MetadataRoute.Sitemap = INDEXED_BLOG_LANGS.filter((l) => l !== "ru").map((l) => ({
    url: `${SITE_URL}${langUrl("/blog", l)}`,
    lastModified: now,
    changeFrequency: "weekly" as const,
    priority: 0.5,
    alternates: { languages: absoluteLanguages(hreflangMap("/blog", INDEXED_BLOG_LANGS)) },
  }));

  const modelPages: MetadataRoute.Sitemap = SEO_MODELS.map((m) => ({
    url: `${SITE_URL}/model/${m.slug}`,
    lastModified: now,
    changeFrequency: "weekly",
    priority: 0.9,
  }));

  const functionPages: MetadataRoute.Sitemap = SEO_FUNCTIONS.map((f) => ({
    url: `${SITE_URL}/ai/${f.slug}`,
    lastModified: now,
    changeFrequency: "weekly",
    priority: 0.8,
  }));

  // Blog articles (best-effort: getArticles never throws and returns [] on error).
  const articles = await getArticles();
  const articlePages: MetadataRoute.Sitemap = articles
    .filter((a) => a?.slug)
    .flatMap((a) => {
      const d = articleDate(a);
      const lm = d ? new Date(d) : now;
      // Переведённая статья: у каждой языковой версии своя запись, все связаны hreflang.
      const langs = indexedLangs(availableLangs(a));
      const path = `/blog/${a.slug}`;
      const alternates =
        langs.length > 1 ? { alternates: { languages: absoluteLanguages(hreflangMap(path, langs)) } } : {};
      return langs.map((lang) => ({
        url: `${SITE_URL}${langUrl(path, lang)}`,
        lastModified: Number.isNaN(lm.getTime()) ? now : lm,
        changeFrequency: "monthly" as const,
        priority: lang === "ru" ? 0.6 : 0.5,
        ...alternates,
      }));
    });

  return [...home, ...modelPages, ...functionPages, ...staticPages, ...blogLangPages, ...articlePages];
}

function absoluteLanguages(map: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(map).map(([lang, path]) => [lang, `${SITE_URL}${path}`]));
}
