/**
 * Акция на пакеты кредитов (ТЗ Fara 06.12.2026; сервер — core/plans/sale.py).
 *
 * Сервер отдаёт в каждом пакете (GET plans/packages/ и plans/packages/value/):
 *   price       — цена сейчас (с акцией, если она идёт);
 *   list_price  — обычная цена;
 *   sale        — { percent, ends_at, seconds_left } или null.
 *
 * Отсчёт ведём от seconds_left и момента ответа, а не от ends_at и часов
 * телефона: те могут спешить или отставать на минуты. Акция кончилась на
 * глазах — витрина сама возвращается к обычной цене (сервер к этой секунде
 * тоже берёт обычную).
 *
 * Личная скидка (промокод-ссылка) с акцией не складывается: действует та,
 * что выгоднее покупателю, и считается она от обычной цены — ровно как
 * _pick_exit_discount на сервере. Иначе на карточке была бы одна сумма, а
 * платёжка попросила бы другую.
 */

export type PackageSale = {
  percent: number;
  /** Конец акции по часам этого браузера (мс). */
  endsAt: number;
};

/** Поля пакета, нужные для цены (как пришли с сервера). */
export type SaleFields = {
  price: number | string;
  list_price?: number | string | null;
  sale?: PackageSale | null;
};

export type ShownPrice = {
  /** Обычная цена: зачёркивается, если платить меньше. */
  list: number;
  /** Сколько спишут. */
  toPay: number;
  /** Откуда скидка: акция, личная скидка или её нет. */
  via: "sale" | "personal" | null;
  /** Процент на плашке. */
  percent: number | null;
  /** Конец акции (мс, часы браузера) — только когда цену даёт акция. */
  saleEndsAt: number | null;
};

const num = (v: unknown): number => {
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
};

/** Цена с личной скидкой — так же, как считает сервер (до копеек, от обычной цены). */
export function personalPrice(list: number, percent: number): number {
  return Math.round(list * (1 - percent / 100) * 100) / 100;
}

/**
 * Акция из ответа сервера. receivedAt — когда пришёл ответ (Date.now()):
 * от него и seconds_left считаем конец по часам браузера.
 */
export function parseSale(raw: unknown, receivedAt: number): PackageSale | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const percent = Math.round(num(r.percent));
  const left = num(r.seconds_left);
  if (percent <= 0 || percent >= 100 || left <= 0) return null;
  return { percent, endsAt: receivedAt + left * 1000 };
}

/** Пакет из ответа сервера: sale превращается в PackageSale, остальное — как было. */
export function withSale<T extends { sale?: unknown }>(pkg: T, receivedAt: number): Omit<T, "sale"> & { sale: PackageSale | null } {
  return { ...pkg, sale: parseSale(pkg.sale, receivedAt) };
}

/**
 * Что показать на карточке и сколько спишут.
 * personalPercent — личная скидка покупателя (только при оплате в сомах), иначе null.
 */
export function shownPrice(pkg: SaleFields, now: number, personalPercent: number | null = null): ShownPrice {
  const current = num(pkg.price);
  const list = pkg.list_price === undefined || pkg.list_price === null ? current : num(pkg.list_price);
  const sale = pkg.sale && pkg.sale.endsAt > now && current > 0 && current < list ? pkg.sale : null;
  const base = sale ? current : list;
  if (personalPercent && personalPercent > 0 && personalPercent < 100) {
    const personal = personalPrice(list, personalPercent);
    if (personal > 0 && personal < base) {
      return { list, toPay: personal, via: "personal", percent: personalPercent, saleEndsAt: null };
    }
  }
  if (sale) return { list, toPay: current, via: "sale", percent: sale.percent, saleEndsAt: sale.endsAt };
  return { list, toPay: list, via: null, percent: null, saleEndsAt: null };
}

/** Цена без личной скидки (рубли, крипта, окно криптооплаты): акция — да, промокод — нет. */
export const salePriceNow = (pkg: SaleFields, now: number): number => shownPrice(pkg, now, null).toPay;

/** Ближайший конец идущей акции среди пакетов (мс) — в эту секунду витрина пересчитает цены. */
export function nextSaleEnd(packages: readonly SaleFields[], now: number): number | null {
  let next: number | null = null;
  for (const p of packages) {
    const end = p.sale?.endsAt;
    if (end && end > now && (next === null || end < next)) next = end;
  }
  return next;
}

/** Одна акция на все пакеты витрины — тогда над карточками пишем «на все пакеты». */
export function commonSale(packages: readonly SaleFields[], now: number): { percent: number; endsAt: number; all: boolean } | null {
  const live = packages.filter((p) => shownPrice(p, now).via === "sale");
  if (!live.length) return null;
  const top = live.reduce((a, b) => ((b.sale?.percent ?? 0) > (a.sale?.percent ?? 0) ? b : a));
  const endsAt = Math.min(...live.map((p) => p.sale?.endsAt ?? Infinity));
  const all =
    live.length === packages.length &&
    live.every((p) => p.sale?.percent === top.sale?.percent && Math.abs((p.sale?.endsAt ?? 0) - endsAt) < 60_000);
  return { percent: top.sale?.percent ?? 0, endsAt, all };
}

/** «1 д 02:03:04» / «02:03:04»: часы-минуты-секунды всегда двумя цифрами. */
export function countdownParts(msLeft: number): { days: number; clock: string } {
  const s = Math.max(0, Math.floor(msLeft / 1000));
  const days = Math.floor(s / 86400);
  const two = (n: number) => String(n).padStart(2, "0");
  const clock = `${two(Math.floor((s % 86400) / 3600))}:${two(Math.floor((s % 3600) / 60))}:${two(s % 60)}`;
  return { days, clock };
}
