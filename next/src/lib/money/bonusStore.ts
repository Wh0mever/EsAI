/**
 * Размеры бонусов из админки: что показать сразу и когда спросить сервер.
 *
 * Вынесено из useBonusSettings, потому что там это уже дважды врало. Сначала
 * числа были вписаны в тексты. Потом значение прошлого визита, прочитанное из
 * памяти браузера, стало считаться свежим ответом — и сервер больше не
 * спрашивали никогда: 22.12.2026 дневную норму подняли с 1 до 5, а все, кто
 * бывал на сайте раньше, продолжали видеть 1.
 *
 * Правило: прошлый визит нужен только для того, чтобы первый кадр был сразу с
 * числом. Сервер спрашиваем на каждой загрузке страницы — один раз на всех.
 */

export type BonusValues = {
  /** Сколько кредитов начисляется за регистрацию. */
  welcome_bonus: number;
  /** До скольки кредитов бесплатно пополняется баланс каждый день. */
  daily_free_credits: number;
};

type BonusStorage = Pick<Storage, "getItem" | "setItem">;

export const BONUS_LS_KEY = "esai-bonus-settings";

/** Числа из ответа сервера или из памяти браузера; битое — null. */
export function parseBonus(raw: unknown): BonusValues | null {
  if (!raw || typeof raw !== "object") return null;
  const o = raw as Record<string, unknown>;
  const welcome = Number(o.welcome_bonus);
  const daily = Number(o.daily_free_credits);
  if (!Number.isFinite(welcome) || !Number.isFinite(daily)) return null;
  return { welcome_bonus: welcome, daily_free_credits: daily };
}

/**
 * Хранилище для useSyncExternalStore: snapshot + subscribe + refresh.
 *
 * load — запрос к серверу (null или исключение — ответа нет);
 * storage — память браузера, функцией: само обращение к ней бывает под запретом.
 */
export function createBonusStore(load: () => Promise<unknown>, storage: () => BonusStorage | null) {
  /** undefined — память браузера ещё не читали, null — числа неизвестны. */
  let value: BonusValues | null | undefined;
  let answered = false;
  let inflight: Promise<void> | null = null;
  const listeners = new Set<() => void>();

  function previousVisit(): BonusValues | null {
    try {
      const raw = storage()?.getItem(BONUS_LS_KEY);
      return raw ? parseBonus(JSON.parse(raw)) : null;
    } catch {
      return null;
    }
  }

  async function ask(): Promise<void> {
    let answer: BonusValues | null = null;
    try {
      answer = parseBonus(await load());
    } catch {
      // Сеть недоступна — остаёмся на числах прошлого визита (или без цифры).
    }
    if (!answer) return;
    answered = true;
    value = answer;
    try {
      storage()?.setItem(BONUS_LS_KEY, JSON.stringify(answer));
    } catch {}
    listeners.forEach((notify) => notify());
  }

  return {
    /** Что показывать: ответ сервера, а до него — числа прошлого визита; null — неизвестны. */
    snapshot(): BonusValues | null {
      if (value === undefined) value = previousVisit();
      return value;
    },

    subscribe(notify: () => void): () => void {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },

    /** Спросить сервер. Запрос один на страницу; после сбоя следующий вызов попробует снова. */
    refresh(): Promise<void> {
      if (answered) return Promise.resolve();
      inflight ??= ask().finally(() => {
        inflight = null;
      });
      return inflight;
    },
  };
}
