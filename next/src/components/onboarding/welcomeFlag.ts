/**
 * Флаг «покажи приветственное окно»: его ставят вход по коду (ответ is_new) и
 * соц-вход (welcome=1) сразу после РЕГИСТРАЦИИ, а снимает окно, когда показалось.
 *
 * Хранится время регистрации, а не «1»: человек, который зарегистрировался из
 * студии и вернулся туда же, увидит окно на главной, только если придёт в
 * ближайшие три дня, — через неделю «твои первые 5 кредитов» уже неправда.
 * Старое значение «1» (до выкладки 08.12.2026) понимаем тоже.
 */
export const WELCOME_FLAG = "esai-show-welcome";
export const WELCOME_MAX_AGE_MS = 3 * 24 * 60 * 60 * 1000;

export function markWelcome(now: number = Date.now()): void {
  try {
    window.localStorage.setItem(WELCOME_FLAG, String(now));
  } catch {
    // localStorage недоступен (приватный режим) — окно просто не покажется
  }
}

/** Решение по значению флага — отдельно от localStorage, чтобы проверять тестом. */
export function welcomeDue(raw: string | null, now: number): boolean {
  if (!raw) return false;
  if (raw === "1") return true;
  if (!/^\d{10,16}$/.test(raw)) return false;
  const at = Number(raw);
  // Время из будущего (часы сбиты) — не дольше минуты «вперёд».
  return now - at < WELCOME_MAX_AGE_MS && at <= now + 60_000;
}

export function readWelcome(now: number = Date.now()): "show" | "stale" | "none" {
  try {
    const raw = window.localStorage.getItem(WELCOME_FLAG);
    if (raw === null) return "none";
    return welcomeDue(raw, now) ? "show" : "stale";
  } catch {
    return "none";
  }
}

export function clearWelcome(): void {
  try {
    window.localStorage.removeItem(WELCOME_FLAG);
  } catch {
    // нечего делать
  }
}
