// Внутри Instagram Telegram и код на почту стоят выше Google; везде ещё порядок прежний.
// Запуск: node --experimental-strip-types --test src/lib/auth/inInstagram.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { isInstagramWindow } from "./inInstagram.ts";
import { detectEnv } from "../../tools/saveEnv.ts";

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko)";
const ANDROID_WV = "Mozilla/5.0 (Linux; Android 14; SM-A155F Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/142.0.7444.102 Mobile Safari/537.36";

const INSIDE = {
  "Instagram на iPhone": `${IPHONE} Mobile/15E148 Instagram 385.0.0.21.95 (iPhone15,3; iOS 18_5; ru_RU; ru; scale=3.00; 1290x2796; 123456789)`,
  "Instagram на iPhone, Safari в строке": `${IPHONE} Version/18.5 Mobile/15E148 Safari/604.1 Instagram 385.0.0.21.95 (iPhone15,3; iOS 18_5; ky_KG; ky; scale=3.00; 1290x2796; 123456789; IABMV/1)`,
  "Instagram на Android": `${ANDROID_WV} Instagram 385.0.0.47.74 Android (34/14; 450dpi; 1080x2130; samsung; SM-A155F; a15; mt6789; ru_RU; 123456789; IABMV/1)`,
};
const OUTSIDE = {
  "Safari": `${IPHONE} Version/18.5 Mobile/15E148 Safari/604.1`,
  "Chrome на iPhone": `${IPHONE} CriOS/142.0.7444.77 Mobile/15E148 Safari/604.1`,
  "Chrome на Android": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Mobile Safari/537.36",
  "Samsung": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/29.0 Chrome/136.0.0.0 Mobile Safari/537.36",
  "Яндекс": "Mozilla/5.0 (Linux; arm_64; Android 14; SM-A155F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 YaBrowser/25.10.0.0 Mobile Safari/537.36",
  "компьютер": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
  "EsAI с экрана «Домой» и окна без имени на iPhone": `${IPHONE} Mobile/15E148`,
  "окно без имени на Android": ANDROID_WV,
  "Facebook": `${IPHONE} Mobile/15E148 [FBAN/FBIOS;FBAV/540.0.0.40.70;FBDV/iPhone15,3;FBSV/18.5]`,
  "Threads": `${IPHONE} Mobile/15E148 Barcelona 385.0.0.21.95 (iPhone15,3; iOS 18_5; ru_RU; ru; scale=3.00; 1290x2796; 123456789)`,
  "TikTok": `${IPHONE} Mobile/15E148 musical_ly_42.0.0 BytedanceWebview/d8a21c6`,
  "Telegram на Android": `${ANDROID_WV} Telegram-Android/12.1.1 (Samsung SM-A155F; Android 14; SDK 34; AVERAGE)`,
  "пусто": "",
};
const hints = (userAgent) => ({
  userAgent, platform: "", maxTouchPoints: 5, uaMobile: null, standalone: false,
  tgProxy: false, tgAndroidBridge: false, tgMiniApp: false, hasShare: false, hasCanShare: false,
});

test("окно Instagram узнаём на iPhone и Android", () => {
  for (const [name, ua] of Object.entries(INSIDE)) assert.equal(isInstagramWindow(ua), true, name);
});

test("обычные браузеры и окна других приложений — не Instagram", () => {
  for (const [name, ua] of Object.entries(OUTSIDE)) assert.equal(isInstagramWindow(ua), false, name);
  assert.equal(isInstagramWindow(undefined), false);
});

test("признак тот же, что в диагностике сохранения", () => {
  for (const [name, ua] of Object.entries({ ...INSIDE, ...OUTSIDE })) {
    assert.equal(isInstagramWindow(ua), detectEnv(hints(ua)).inApp === "instagram", name);
  }
});

/** Разметка без комментариев: слова в них не должны ни держать проверку, ни ронять её. */
const markup = (path) =>
  readFileSync(new URL(path, import.meta.url), "utf8")
    .replace(/\{?\/\*[\s\S]*?\*\/\}?/g, "")
    .replace(/^\s*\/\/.*$/gm, "")
    .replace(/\s+/g, " ");
/**
 * Куски идут в файле в этом порядке, и каждый — один раз. Условие и кнопка — одним куском
 * вместе с соседями: иначе скобка, закрытая раньше, дала бы вторую кнопку Google, а чужое
 * условие вокруг — ни одной, и проверка бы промолчала.
 */
function inOrder(src, parts) {
  let at = -1;
  for (const part of parts) {
    const i = src.indexOf(part);
    assert.ok(i > at, `не на месте: ${part}`);
    assert.equal(src.indexOf(part, i + 1), -1, `дважды: ${part}`);
    at = i;
  }
}
const blocks = (src) => src.split("<SocialAuthButtons").length - 1;

test("страница входа: Telegram, код на почту, Google — только внутри Instagram", () => {
  const src = markup("../../app/auth/signin/page.tsx");
  inOrder(src, [
    "const googleLast = useGoogleLast();",
    '</div> <SocialAuthButtons show={googleLast ? "telegram" : "both"} /> {orLine} <SmartForm',
    "</SmartForm>",
    ')} {googleLast && ( <> {orLine} <SocialAuthButtons show="google" /> </> )} <p',
  ]);
  assert.equal(blocks(src), 2);
});

test("окно «Продолжим?»: тот же порядок", () => {
  const src = markup("../../components/chat/GuestLimitModal.tsx");
  inOrder(src, [
    "const googleLast = useGoogleLast();",
    '</p> <SocialAuthButtons show={googleLast ? "telegram" : "both"} /> <Link href={`/auth/signin?next=',
    '</Link> {googleLast && ( <div className="mt-4"> <SocialAuthButtons show="google" /> </div> )} </div>',
  ]);
  assert.equal(blocks(src), 2);
});

test("вне Instagram обе кнопки и Google первая", () => {
  inOrder(markup("../../components/auth/SocialAuthButtons.tsx"), [
    'show = "both"',
    '<div className="w-full flex flex-col items-center gap-3"> {show !== "telegram" && ( <a href="/api/users/accounts/google/login/?process=login"',
    '</a> )} {show !== "google" && <TelegramLoginButton />} </div>',
  ]);
  // На сервере и при гидрации — прежний порядок: разметка не расходится.
  inOrder(markup("../../components/auth/useGoogleLast.ts"), [
    "const inInstagram = () => isInstagramWindow(navigator.userAgent);",
    "const onServer = () => false;",
    "{ return useSyncExternalStore(noopSubscribe, inInstagram, onServer); }",
  ]);
});
