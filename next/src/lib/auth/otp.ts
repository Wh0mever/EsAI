/**
 * Вход по коду с почты: что помнить, сколько ждать и какими словами отвечать.
 *
 * Без React и без сети: страница входа только показывает то, что решено здесь, а
 * проверяет это otp.test.mjs. Коды ответов сервера — core/users/views.py
 * (SigninApiView и VerifyCodeApiView), сроки — core/users/signin_code.py.
 */

/** Столько код живёт после письма. Дольше помнить, что его просили, незачем. */
export const CODE_TTL_MS = 10 * 60 * 1000;
const CODE_TTL_S = CODE_TTL_MS / 1000;
/** Пауза до следующего письма, если сервер её не назвал. Сама пауза растёт: 1, 3, 10 минут. */
export const RESEND_AFTER_S = 60;

const STORE_KEY = "esai.signin.code.v1";

export type SigninStep = "request" | "verify";

/** Код уже отправлен: вернулись на страницу — сразу показываем поле для него. */
export type SentCode = {
	email: string;
	/** Когда ушло последнее письмо, мс. */
	sentAt: number;
	/** С какого времени можно просить письмо снова, мс. */
	retryAt: number;
};

// ------------------------------------------------------------- что ввёл человек

/** Пробелы и невидимые знаки: приезжают с подсказкой клавиатуры и с копированием. */
const BLANKS = /[\s\u200B-\u200F\u2060\uFEFF]/g;
/** Одна «собака», точка в домене, только латиница: другие письма хостинг не доставит. */
const EMAIL = /^[^@,;:<>()[\]"\\]+@[^@.,;:<>()[\]"\\]+(\.[^@.,;:<>()[\]"\\]+)*\.[^@.,;:<>()[\]"\\]{2,}$/;
const NON_ASCII = /[^\x21-\x7E]/;
/** «gmail.сom» с русской «с»: Chrome отдаёт такой домен уже латиницей, вида «gmail.xn--…». */
const PUNYCODE = /[@.]xn--/;

/**
 * Адрес в том виде, в котором его ждёт сервер; null — это не адрес. Пробелы и точку
 * в конце убираем сами: их ставит клавиатура телефона, а не человек.
 */
export function cleanEmail(raw: unknown): string | null {
	if (typeof raw !== "string") return null;
	const email = raw.replace(BLANKS, "").replace(/[.,;]+$/, "").toLowerCase();
	return EMAIL.test(email) && !NON_ASCII.test(email) && !PUNYCODE.test(email) ? email : null;
}

// Без (?<!…): старые iPhone (до 16.4) такую запись не понимают и роняют всю страницу.
const SIX_DIGITS = /(?:^|\D)(\d{6})(?!\d)/;

/**
 * Код из того, что ввели или вставили. Вставили письмо или его тему целиком — берём
 * отдельную шестёрку цифр. Длину не ограничиваем: у тестового входа платёжной
 * системы код длиннее шести цифр.
 */
export function cleanCode(raw: unknown): string {
	if (typeof raw !== "string") return "";
	const compact = raw.replace(BLANKS, "").replace(/[-\u2010-\u2015]/g, "");
	if (/^\d*$/.test(compact)) return compact;
	const six = SIX_DIGITS.exec(raw) ?? SIX_DIGITS.exec(compact);
	return six ? six[1] : compact.replace(/\D/g, "");
}

// ------------------------------------------------------------------ память и отсчёт

export function parseSentCode(raw: string | null, now: number): SentCode | null {
	if (!raw) return null;
	try {
		const saved = JSON.parse(raw) as Partial<SentCode> | null;
		const email = cleanEmail(saved?.email);
		const sentAt = Number(saved?.sentAt);
		const age = now - sentAt;
		// Отрицательный возраст — часы перевели назад: сколько коду лет, уже не узнать.
		if (!email || !Number.isFinite(age) || age < 0 || age >= CODE_TTL_MS) return null;
		return { email, sentAt, retryAt: Number(saved?.retryAt) || 0 };
	} catch {
		return null;
	}
}

/** Код, который просили в этом браузере и который ещё должен работать. */
export function loadSentCode(now = Date.now()): SentCode | null {
	try {
		return parseSentCode(window.localStorage.getItem(STORE_KEY), now);
	} catch {
		return null;
	}
}

export function saveSentCode(value: SentCode): void {
	try {
		window.localStorage.setItem(STORE_KEY, JSON.stringify(value));
	} catch {
		// Приватный режим: после перезагрузки код придётся попросить снова — как раньше.
	}
}

export function forgetSentCode(): void {
	try {
		window.localStorage.removeItem(STORE_KEY);
	} catch {}
}

/** Сколько секунд ждать до нового письма; 0 — уже можно. */
export function secondsLeft(retryAt: number, now: number): number {
	const left = Math.ceil((retryAt - now) / 1000);
	// Ждать дольше, чем живёт сам код, не бывает: перевели часы — кнопку не запираем.
	return left > 0 && left <= CODE_TTL_S ? left : 0;
}

/** «0:59» — одинаково на всех языках. */
export function clock(seconds: number): string {
	return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// --------------------------------------------------------- что ответить на ответ сервера

export type Verdict = {
	/** На каком шаге человеку быть дальше. */
	step: SigninStep;
	/** Что написать под полем: ключ перевода; null — слова не нужны. */
	key: string | null;
	values?: Record<string, string | number>;
	tone: "error" | "info";
	/** Дело во введённом: подсветить поле и вернуть в него курсор. */
	invalid?: boolean;
	/** Письмо у человека есть (ушло сейчас или раньше, и код из него ещё годится). */
	sent?: boolean;
	/** Через сколько секунд можно просить письмо снова. */
	retryAfter?: number;
	/** Сколько секунд ещё годится код из этого письма. */
	expiresIn?: number;
	/** Этот код уже не сработает: поле очистить. */
	dead?: boolean;
};

export type Reply = { status: number; data: unknown };

function fields(data: unknown): Record<string, unknown> {
	return data && typeof data === "object" && !Array.isArray(data) ? (data as Record<string, unknown>) : {};
}

function seconds(value: unknown, fallback: number): number {
	const n = Number(value);
	return Number.isFinite(n) && n > 0 && n <= CODE_TTL_S ? Math.ceil(n) : fallback;
}

/** Письмо у человека: сколько ждать до следующего и сколько ещё годится код из этого. */
function mailed(d: Record<string, unknown>): Pick<Verdict, "sent" | "retryAfter" | "expiresIn"> {
	return {
		sent: true,
		retryAfter: seconds(d.retry_after, RESEND_AFTER_S),
		expiresIn: seconds(d.expires_in, CODE_TTL_S),
	};
}

/** Попросили письмо с кодом. step — с какого шага просили: «verify» — это «Отправить ещё раз». */
export function afterRequest(reply: Reply, step: SigninStep): Verdict {
	const d = fields(reply.data);
	const code = d.error_code;
	if (d.status === "success") {
		return { step: "verify", key: step === "verify" ? "auth.resent" : null, tone: "info", ...mailed(d) };
	}
	// Письмо ушло недавно: это не ошибка, код у человека уже есть. Раньше страница
	// оставалась на вводе почты, и вписать его было некуда.
	if (code === "cooldown") {
		return { step: "verify", key: "auth.code_already", tone: "info", ...mailed(d) };
	}
	if (code === "mail_limit") {
		// Почта хостинга отказала до следующего часа: каждую секунду её не дёргаем.
		return d.code_alive === true
			? { step: "verify", key: "auth.mail_limit_code_alive", tone: "error", retryAfter: RESEND_AFTER_S }
			: { step, key: "status_extended.mail_limit", tone: "error", retryAfter: RESEND_AFTER_S };
	}
	if (code === "mail_failed" && d.code_alive === true) {
		return { step: "verify", key: "auth.mail_failed_code_alive", tone: "error", retryAfter: 0 };
	}
	if (code === "bad_email") return { step: "request", key: "auth.email_bad", tone: "error", invalid: true };
	if (code === "blocked") return { step: "request", key: "auth.blocked", tone: "error" };
	if (reply.status === 429) return { step, key: "auth.too_fast", tone: "error" };
	if (reply.status === 0) return { step, key: "auth.offline", tone: "error" };
	return { step, key: "auth.mail_failed", tone: "error" };
}

/** Что запомнить, когда открыт шаг с кодом. known — прошлая запись этого браузера. */
export function sentCodeAfter(
	email: string, verdict: Verdict, known: SentCode | null, now: number, retryAt: number,
): SentCode {
	if (!verdict.sent) {
		// Новое письмо не ушло, работает код из прошлого: его возраст прежний. Не знаем
		// возраста (просили на другом устройстве) — помним код с этой минуты.
		return { email, sentAt: known?.email === email ? known.sentAt : now, retryAt };
	}
	const age = CODE_TTL_S - (verdict.expiresIn ?? CODE_TTL_S);
	return { email, sentAt: now - age * 1000, retryAt };
}

/** Код проверили, и вход не открылся. */
export function afterConfirm(reply: Reply): Verdict {
	const d = fields(reply.data);
	const bad = (key: string, more: Partial<Verdict> = {}): Verdict => ({ step: "verify", key, tone: "error", ...more });
	// Код больше не годится. Новый бывает можно просить раньше, чем шёл отсчёт, — сервер скажет, когда.
	const gone = (key: string): Verdict => {
		const wait = Number(d.retry_after ?? NaN);
		return bad(key, { dead: true, ...(wait >= 0 && wait <= CODE_TTL_S ? { retryAfter: Math.ceil(wait) } : {}) });
	};
	switch (d.error_code) {
		case "empty_code":
			return bad("auth.code_empty", { invalid: true });
		case "wrong_code": {
			const left = Number(d.attempts_left);
			// Сначала советуем, что проверить, и только под конец предупреждаем про попытки.
			return left > 0 && left <= 2
				? bad("auth.code_wrong_left", { invalid: true, values: { left } })
				: bad("auth.code_wrong", { invalid: true });
		}
		case "code_expired":
			return gone("auth.code_expired");
		case "too_many":
			return gone("auth.code_too_many");
		case "pause":
			return bad("auth.code_pause", { values: { minutes: Math.max(1, Math.ceil((Number(d.retry_after) || 0) / 60)) } });
		case "day_limit":
			return bad("auth.code_day_limit");
		case "blocked":
			return bad("auth.blocked");
	}
	if (reply.status === 429) return bad("auth.too_fast");
	if (reply.status === 0) return bad("auth.offline");
	return bad("auth.login_failed");
}
