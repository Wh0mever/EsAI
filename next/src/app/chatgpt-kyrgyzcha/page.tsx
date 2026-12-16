import type { Metadata } from "next";
import Link from "next/link";
import SeoShell from "@/components/seo/SeoShell";
import { CHAT_PATH } from "@/lib/nav/paths";
import { SITE_NAME, absoluteUrl, OG_IMAGE, OG_IMAGE_ALT, OG_IMAGE_META } from "@/lib/seo/site";
import { breadcrumbJsonLd, faqJsonLd, jsonLdScript } from "@/lib/seo/jsonLd";

// «ChatGPT кыргызча» — страница под самый частый небрендовый запрос сайта (SEO 17.12.2026).
// В Search Console запросы «чат джипити / чат гпт / чачи пити кыргызча» дают ~1000 показов
// в месяц при позиции 5–6, а своей страницы под них не было: показывалась статья блога
// о кыргызском интерфейсе. Статья отвечает «как переключить язык», эта страница — «где
// сразу начать». Кыргызские блоки помечены lang="ky".

const PATH = "/chatgpt-kyrgyzcha";
const TITLE = "ChatGPT кыргызча онлайн — чат GPT на кыргызском языке";
const DESCRIPTION =
  "Пишите ChatGPT по-кыргызски и получайте ответы на кыргызском. ChatGPT, Claude, Gemini и DeepSeek в одном чате, без VPN, оплата в сомах. Первые вопросы — бесплатно.";

type Faq = { q: string; a: string; ky?: boolean };

const FAQ: Faq[] = [
  {
    q: "Есть ли ChatGPT на кыргызском языке?",
    a: "Да. В EsAI можно писать ChatGPT по-кыргызски и получать ответы на кыргызском. Интерфейс сайта тоже переключается на кыргызский язык.",
  },
  {
    q: "Чат GPT, чат джипити, «чачи пити» — это одно и то же?",
    a: "Да, это всё ChatGPT. Как бы вы ни искали — «чат гпт кыргызча», «чат джипити кыргызча» или «чачи пити» — здесь можно сразу начать разговор.",
  },
  {
    q: "Это бесплатно?",
    a: "Первые вопросы в чате — бесплатно и без регистрации. Дальше работают кредиты: их покупают в сомах по QR-коду или картой, без подписки.",
  },
  {
    q: "Нужен ли VPN или зарубежная карта?",
    a: "Нет. esai.kg открывается в Кыргызстане напрямую, а оплата — в сомах.",
  },
  {
    q: "Чем EsAI отличается от chatgpt.com?",
    a: "В одном аккаунте — ChatGPT, Claude, Gemini, DeepSeek и другие нейросети, кыргызский интерфейс и оплата в сомах. Там же — мультстудия, видео и картинки.",
  },
  {
    q: "Есть ли приложение?",
    a: "Сайт устанавливается на телефон как приложение: откройте esai.kg в браузере и выберите «Добавить на главный экран» или «Установить приложение».",
  },
  {
    q: "ChatGPT кыргызча сүйлөйбү?",
    a: "Ооба. Суроону кыргызча жазыңыз — жоопту да кыргызча аласыз.",
    ky: true,
  },
  {
    q: "Акысызбы?",
    a: "Алгачкы суроолор акысыз жана каттоосуз. Андан ары кредит керек: аны сом менен QR-код же карта аркылуу сатып аласыз, жазылуу талап кылынбайт.",
    ky: true,
  },
  {
    q: "VPN керекпи?",
    a: "Жок. esai.kg Кыргызстанда түз эле ачылат.",
    ky: true,
  },
];

// Примеры вопросов по-кыргызски: клик открывает чат с готовым текстом в поле ввода.
const EXAMPLES: string[] = [
  "Апама туулган күнүнө кыргызча куттуктоо жазып берчи",
  "Бул текстти орусчадан кыргызчага которуп бер: ",
  "Чакан дүкөнүм үчүн Instagram'га пост жазып бер",
  "Математикадан бул маселени түшүндүрүп бер: ",
  "Жумушка тапшыруу үчүн резюме түзүүгө жардам бер",
  "Англис тилин 30 күндө үйрөнүүгө план түзүп бер",
];

const WHY: { title: string; text: string }[] = [
  { title: "Понимает кыргызский", text: "Пишите вопрос по-кыргызски, по-русски или вперемешку — ответ будет на нужном языке." },
  { title: "Все нейросети в одном чате", text: "ChatGPT, Claude, Gemini и DeepSeek — переключайтесь между моделями в одном окне." },
  { title: "Без VPN и зарубежной карты", text: "Сайт работает в Кыргызстане напрямую, кредиты покупаются в сомах." },
  { title: "Не только текст", text: "В том же аккаунте — мультфильмы, видео, картинки и озвучка на кыргызском." },
];

const chatWith = (q: string) => `${CHAT_PATH}?${new URLSearchParams({ q }).toString()}`;

export const metadata: Metadata = {
  title: `${TITLE} — ${SITE_NAME}`,
  description: DESCRIPTION,
  alternates: { canonical: PATH },
  openGraph: {
    title: `${TITLE} — ${SITE_NAME}`,
    description: DESCRIPTION,
    url: absoluteUrl(PATH),
    siteName: SITE_NAME,
    type: "website",
    locale: "ru_RU",
    images: [OG_IMAGE_META],
  },
  twitter: {
    card: "summary_large_image",
    title: `${TITLE} — ${SITE_NAME}`,
    description: DESCRIPTION,
    images: [{ url: OG_IMAGE, alt: OG_IMAGE_ALT }],
  },
};

const ctaClass =
  "inline-flex items-center rounded-full bg-accent text-on-accent font-semibold px-6 py-3 hover:bg-accent-strong transition-colors";

export default function ChatgptKyrgyzchaPage() {
  const breadcrumb = breadcrumbJsonLd([
    { name: "Главная", url: "/" },
    { name: "ChatGPT кыргызча", url: PATH },
  ]);
  const faq = faqJsonLd(FAQ.map(({ q, a }) => ({ q, a })));

  return (
    <SeoShell>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: jsonLdScript(breadcrumb) }} />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: jsonLdScript(faq) }} />

      <nav aria-label="Навигация" className="text-sm text-muted mb-6">
        <ol className="flex flex-wrap items-center gap-1">
          <li><Link href="/" className="hover:text-foreground">Главная</Link></li>
          <li aria-hidden>/</li>
          <li className="text-foreground">ChatGPT кыргызча</li>
        </ol>
      </nav>

      <article>
        <header className="mb-10">
          <h1 className="text-3xl sm:text-4xl font-bold leading-tight">
            ChatGPT кыргызча — чат GPT на кыргызском языке
          </h1>
          <p className="mt-4 text-base sm:text-lg text-muted leading-relaxed">
            Задайте вопрос ChatGPT по-кыргызски — и получите ответ на кыргызском. В {SITE_NAME} собраны ChatGPT,
            Claude, Gemini и DeepSeek: без VPN, с оплатой в сомах. Первые вопросы — бесплатно и без регистрации.
          </p>
          <p lang="ky" className="mt-3 text-base sm:text-lg text-muted leading-relaxed">
            ChatGPT, Claude, Gemini жана DeepSeek — баары бир жерде. Кыргызча суроо бериңиз — кыргызча жооп
            аласыз. VPN керек эмес, төлөм сом менен.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link href={CHAT_PATH} className={ctaClass}>
              Открыть чат
            </Link>
            <Link
              href={chatWith("Салам! Кыргызча сүйлөшөлү.")}
              lang="ky"
              className="inline-flex items-center rounded-full border border-border font-semibold px-6 py-3 hover:border-accent/60 transition-colors"
            >
              Кыргызча баштоо
            </Link>
          </div>
        </header>

        <section className="mb-10" aria-labelledby="examples">
          <h2 id="examples" className="text-2xl font-bold mb-2">Спросите по-кыргызски</h2>
          <p className="text-sm text-muted mb-4">Нажмите на пример — он откроется в чате, останется отправить.</p>
          <ul className="grid sm:grid-cols-2 gap-3">
            {EXAMPLES.map((e) => (
              <li key={e}>
                <Link
                  href={chatWith(e)}
                  lang="ky"
                  className="block h-full rounded-xl border border-border bg-surface p-4 text-sm sm:text-base hover:border-accent/60 transition-colors"
                >
                  <span className="text-accent mr-2" aria-hidden>→</span>
                  {e.replace(/:\s*$/, "")}
                </Link>
              </li>
            ))}
          </ul>
        </section>

        <section className="mb-10" aria-labelledby="why">
          <h2 id="why" className="text-2xl font-bold mb-4">Почему {SITE_NAME}</h2>
          <div className="grid sm:grid-cols-2 gap-3">
            {WHY.map((w) => (
              <div key={w.title} className="rounded-xl border border-border bg-surface p-4">
                <h3 className="font-semibold">{w.title}</h3>
                <p className="mt-1 text-sm text-muted leading-relaxed">{w.text}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="mb-10" aria-labelledby="how">
          <h2 id="how" className="text-2xl font-bold mb-4">Как начать</h2>
          <ol className="space-y-3 list-decimal pl-5 text-sm sm:text-base">
            <li>Откройте <Link href={CHAT_PATH} className="text-accent hover:underline">чат</Link> — регистрация для первых вопросов не нужна.</li>
            <li>Напишите вопрос по-кыргызски или по-русски. Нейросеть можно сменить прямо в чате.</li>
            <li>
              Чтобы весь сайт был на кыргызском, переключите язык в меню.{" "}
              <Link href="/blog/chatgpt-kyrgyzcha" className="text-accent hover:underline">
                Как переключить интерфейс на кыргызский
              </Link>
            </li>
          </ol>
        </section>

        <section className="mb-10" aria-labelledby="faq">
          <h2 id="faq" className="text-2xl font-bold mb-4">Частые вопросы</h2>
          <div className="space-y-3">
            {FAQ.map((f) => (
              <details key={f.q} lang={f.ky ? "ky" : undefined} className="rounded-xl border border-border bg-surface p-4 group">
                <summary className="cursor-pointer font-medium list-none flex items-center justify-between gap-3">
                  {f.q}
                  <span className="text-muted group-open:rotate-180 transition-transform" aria-hidden>⌄</span>
                </summary>
                <p className="mt-2 text-sm text-muted leading-relaxed">{f.a}</p>
              </details>
            ))}
          </div>
        </section>

        <section className="mb-10 rounded-2xl border border-border bg-accent-soft p-6 text-center">
          <h2 className="text-xl font-bold mb-2">Начните бесплатно</h2>
          <p className="text-sm text-muted mb-4">ChatGPT на кыргызском — прямо в браузере, без VPN.</p>
          <Link href={CHAT_PATH} className={ctaClass}>
            Открыть чат
          </Link>
        </section>

        <section aria-labelledby="more">
          <h2 id="more" className="text-2xl font-bold mb-4">Ещё по теме</h2>
          <div className="grid sm:grid-cols-3 gap-3">
            {[
              { href: "/model/chatgpt", label: "ChatGPT онлайн без VPN" },
              { href: "/blog/chatgpt-kyrgyzcha", label: "Кыргызский интерфейс EsAI" },
              { href: "/pricing", label: "Цены в сомах" },
            ].map((l) => (
              <Link
                key={l.href}
                href={l.href}
                className="rounded-xl border border-border bg-surface p-4 font-semibold hover:border-accent/60 transition-colors"
              >
                {l.label}
              </Link>
            ))}
          </div>
        </section>
      </article>
    </SeoShell>
  );
}
