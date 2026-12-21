"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import dynamic from "next/dynamic";
import { Modal } from "@/components/dialog/Dialog";
import { fetchData } from "@/tools/fetchData";
import Cookies from "js-cookie";
import { usePackagesValue } from "@/hooks/usePackagesValue";
import { refreshKgsMethods, useCurrency } from "@/hooks/useCurrency";
import type { PackageValue } from "@/types/pricing";
import CurrencySwitch from "@/components/pricing/CurrencySwitch";
import PackageCarousel, { PackagePickerHead, recommendLabelKey } from "@/components/pricing/PackageCarousel";
import { packageCredits, recommendPackage } from "@/lib/packagePick";
import type { PackageNeed } from "@/lib/packagePick";
import { apiLang } from "@/lib/apiLang";
import { useCryptoCurrencies } from "@/hooks/useCryptoCurrencies";
import { formatPrice } from "@/lib/currency";
import { useActiveDiscount } from "@/hooks/useActiveDiscount";
import DiscountBanner from "@/components/pricing/DiscountBanner";
import { nextSaleEnd, salePriceNow, shownPrice, withSale } from "@/lib/packageSale";
import type { PackageSale } from "@/lib/packageSale";
import { SaleCountdown, useSalePriceLabels } from "@/components/pricing/SaleCountdown";
import type { KgsMethodKey } from "@/lib/currency";
import { trackFunnel } from "@/tools/funnel";
import KgsMethodModal from "@/components/payments/KgsMethodModal";
import { useQrReturn } from "@/hooks/useQrReturn";
import { isQrInvoice } from "@/lib/qrpay";
import { saveQrSession } from "@/lib/qrSession";
import type { QrInvoice } from "@/types/qrpay";

// Значки монет и QR нужны только тому, кто выбрал крипту, — в общий бандл
// чата они не попадают.
const CryptoCheckoutModal = dynamic(
  () => import("@/components/payments/crypto/CryptoCheckoutModal"),
  { ssr: false }
);

// Экран оплаты по единому QR — то же правило: грузим только выбравшему QR.
const QrCheckoutModal = dynamic(
  () => import("@/components/payments/qr/QrCheckoutModal"),
  { ssr: false }
);

type Pkg = {
  id: number | string;
  name: string;
  tokens: number;
  bonus_tokens?: number;
  /** цена сейчас — с акцией, если она идёт (core/plans/sale.py) */
  price: number;
  /** обычная цена */
  list_price?: number | string;
  /** акция: процент и конец по часам браузера (lib/packageSale) */
  sale: PackageSale | null;
  currency: string;
  sort_order?: number;
  badge?: string;
  featured?: boolean;
};

type Props = {
  open: boolean;
  onClose: () => void;
  /**
   * Куда вернуть человека со страницы банка: свой путь без «?» и «#»
   * (иначе сервер молча заменит его профилем). Без него — профиль, как раньше.
   */
  returnTo?: string;
  /**
   * Нехватка на операцию, с которой открыли окно («Создать» без кредитов).
   * Первым встанет самый дешёвый пакет, которого хватит. Без неё — первый.
   */
  need?: PackageNeed | null;
};

/**
 * Ответ POST /api/plans/purchase/ для оплаты картой: ссылка на страницу банка
 * (ключ зависит от платёжной системы). QR-счёт приходит тем же запросом — его
 * отличает isQrInvoice.
 */
type PurchaseAnswer = {
  redirect_url?: string;
  payment_url?: string;
  url?: string;
  checkout_url?: string;
};

/**
 * TopUpModal — lists token packages (GET /api/plans/packages/) and starts a
 * purchase (POST /api/plans/purchase/). Purchase response is expected to carry
 * a payment URL/params (FreedomPay); we redirect to it when present and degrade
 * gracefully otherwise.
 *
 * Additionally shows a compact "Примерно хватит на" block per card, backed
 * by the shared usePackagesValue() hook (public GET /api/plans/packages/value/,
 * same contract/wording as TokenPackages on /pricing and HomePricingPreview).
 * This is purely additive/informational — merged by id, never gates or
 * touches the purchase flow (price/tokens/buy button) above. TopUpModal is
 * mounted permanently in ChatWorkspace (Modal just renders null while
 * closed), so the hook is gated with usePackagesValue(open) to avoid
 * hitting the endpoint on every chat load — the fetch fires once, the
 * first time the modal is opened.
 */
export default function TopUpModal({ open, onClose, returnTo, need = null }: Props) {
  const { t, i18n } = useTranslation("common");
  const [packages, setPackages] = useState<Pkg[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [buyingId, setBuyingId] = useState<string | number | null>(null);
  const { data: valuePackages } = usePackagesValue(open);
  // Валюта — общее состояние с /pricing и главной (localStorage/cookie, см.
  // useCurrency.ts); переключатель отрисовывается и здесь тоже (жалоба
  // клиента: при клике на баланс в чате открывалось без рублей — раньше
  // тут читалась только уже выбранная валюта, сменить её можно было лишь
  // на /pricing).
  const { currency, setCurrency, cryptoEnabled, kgsMethods, format } = useCurrency();
  // Скидка (промокод или «при уходе»): сервер применяет её при оплате в сомах —
  // и окно показывает ту же сумму, что попросит банк.
  const { discount, secondsLeft } = useActiveDiscount(open);
  // Часы цен: двигаются при каждом ответе сервера и в секунду конца акции —
  // кончилась на глазах, и цена сама вернулась к обычной.
  const [clock, setClock] = useState(() => Date.now());
  // Сомы: акция или личная скидка — что дешевле (как на сервере); они не складываются.
  // Окна выбора способа и криптооплаты держат пакет, выбранный кликом, а цены окно
  // перечитывает раз в минуту: сумму берём из свежего пакета с тем же номером.
  const fresh = (pkg: Pkg): Pkg => packages.find((p) => p.id === pkg.id) ?? pkg;
  const somPrice = (pkg: Pkg) => shownPrice(fresh(pkg), clock, discount ? discount.percent : null).toPay;
  const saleLabels = useSalePriceLabels();
  const crypto = useCryptoCurrencies(open);
  const [checkout, setCheckout] = useState<Pkg | null>(null);
  // Оплата в сомах: окно «банк или карта» перед уходом на страницу Freedom Pay.
  // Пустой список способов — выбора нет, «Купить» работает как раньше.
  const [kgsPick, setKgsPick] = useState<Pkg | null>(null);
  const [kgsBusy, setKgsBusy] = useState<KgsMethodKey | null>(null);
  const [kgsError, setKgsError] = useState("");
  // Номер «сеанса» окна выбора: закрыли окно — ответ на запрос, начатый в
  // нём, уже никуда не ведёт (ни на страницу банка, ни в текст ошибки).
  const kgsSession = useRef(0);
  // Единый QR: свой экран оплаты вместо ухода на страницу банка.
  const [qrCheckout, setQrCheckout] = useState<{ pkg: Pkg; initial: QrInvoice } | null>(null);
  // Оплата по QR прошла: «Оплачено» человек должен успеть увидеть, поэтому
  // всё закрываем не в момент оплаты, а когда он сам закроет экран.
  const qrPaid = useRef(false);
  // «Оплатил в приложении банка и вернулся на перезагруженную страницу».
  // Окно пополнения живёт в чате и студиях постоянно, так что это и точка
  // возврата для них — хук работает независимо от того, открыто ли окно.
  const { ret: qrReturn, dismiss: dismissQrReturn } = useQrReturn();
  const valueById = useMemo(() => {
    const map: Record<string, PackageValue> = {};
    for (const item of valuePackages) {
      if (item && item.value) map[String(item.id)] = item.value;
    }
    return map;
  }, [valuePackages]);

  // Тихое перечитывание цен, пока окно открыто: акцию могли поставить или снять в
  // админке. Номер растёт раз в минуту и при возврате на вкладку.
  const [priceReload, setPriceReload] = useState(0);
  const hasPackagesRef = useRef(false);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    // Перечитывание поверх уже показанных пакетов — без скелета и без ошибки поверх них.
    const quiet = priceReload > 0 && hasPackagesRef.current;
    if (!quiet) {
      setLoading(true);
      setError("");
    }
    (async () => {
      try {
        const res = await fetchData<(Omit<Pkg, "sale"> & { sale?: unknown })[]>(
          `plans/packages/?lang=${apiLang(i18n.language)}`, "GET", null, false
        );
        if (cancelled) return;
        if (res?.ok && Array.isArray(res.data)) {
          const receivedAt = Date.now();
          const list = res.data.map((p) => withSale(p, receivedAt)).sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
          hasPackagesRef.current = list.length > 0;
          setPackages(list);
          setClock(receivedAt);
        } else if (!quiet) setError(t("topup.load_error", { defaultValue: "Не удалось загрузить пакеты" }));
      } catch {
        if (!cancelled && !quiet) setError(t("topup.load_error", { defaultValue: "Не удалось загрузить пакеты" }));
      } finally {
        if (!cancelled && !quiet) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [open, t, i18n.language, priceReload]);

  useEffect(() => {
    if (!open) return;
    const bump = () => {
      if (document.visibilityState === "visible") setPriceReload((n) => n + 1);
    };
    const id = window.setInterval(bump, 60_000);
    document.addEventListener("visibilitychange", bump);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", bump);
    };
  }, [open]);

  // Акция кончилась, пока окно открыто, — в ту же секунду цены обычные.
  useEffect(() => {
    if (!open) return;
    const end = nextSaleEnd(packages, clock);
    if (end === null) return;
    const wait = Math.min(Math.max(0, end - Date.now()) + 50, 6 * 3600_000);
    const id = window.setTimeout(() => setClock(Date.now()), wait);
    return () => window.clearTimeout(id);
  }, [open, packages, clock]);

  // Вернулись со страницы банка кнопкой «назад»: браузер может поднять
  // страницу из памяти как была — с крутящейся кнопкой способа. Снимаем её.
  useEffect(() => {
    const onShow = (e: PageTransitionEvent) => {
      if (e.persisted) setKgsBusy(null);
    };
    window.addEventListener("pageshow", onShow);
    return () => window.removeEventListener("pageshow", onShow);
  }, []);

  const openKgsChooser = (pkg: Pkg) => {
    setError("");
    setKgsError("");
    setKgsBusy(null);
    setKgsPick(pkg);
  };

  const closeKgsChooser = () => {
    kgsSession.current += 1;
    setKgsPick(null);
    setKgsBusy(null);
    setKgsError("");
  };

  const purchase = async (pkg: Pkg) => {
    // Считаем нажатие, как на /pricing: без этого покупки из чата и студий
    // в воронке начинались сразу с платежа.
    trackFunnel("topup_click", {
      package_id: pkg.id,
      currency,
      authed: Boolean(Cookies.get("access")),
    });
    // Крипта: свой экран оплаты вместо ухода на страницу банка.
    if (currency === "USD") {
      // Список монет ещё не пришёл или метод закрыт — на банк в сомах
      // человека, выбравшего крипту, не уводим.
      if (!crypto.enabled) {
        setError(t("crypto.no_coins", { defaultValue: "Монеты пока недоступны. Попробуйте позже." }));
        return;
      }
      setCheckout(pkg);
      return;
    }
    // Сомы: сначала спрашиваем, чем удобнее платить — банком или картой.
    if (currency !== "RUB" && kgsMethods.length > 0) {
      openKgsChooser(pkg);
      return;
    }
    await startCardPurchase(pkg, currency === "RUB" ? "RUB" : "KGS");
  };

  const onKgsPick = (method: KgsMethodKey) => {
    if (!kgsPick) return;
    trackFunnel("kgs_method_pick", { package_id: kgsPick.id, method });
    void startCardPurchase(kgsPick, "KGS", method);
  };

  /** Текст ошибки для окна выбора способа: коды сервера человеку не показываем. */
  const kgsPurchaseError = (status?: number, code?: string): string => {
    if (status === 401) {
      return t("crypto.err_unauthorized", {
        defaultValue: "Сессия истекла. Войдите снова, чтобы продолжить.",
      });
    }
    if (code === "method_unavailable") {
      // Способ выключили, пока окно выбора было открыто.
      return t("kgspay.err_method_unavailable", {
        defaultValue: "Этот способ сейчас недоступен. Выберите другой.",
      });
    }
    // Единый QR. qr_busy может прийти и на клик по карте: сервер сначала
    // выясняет судьбу предыдущего QR этого человека.
    if (code === "qr_too_often") {
      return t("kgspay.err_qr_too_often", {
        defaultValue: "Слишком много попыток — подождите минуту и попробуйте снова.",
      });
    }
    if (code === "qr_busy") {
      return t("kgspay.err_qr_busy", {
        defaultValue: "Проверяем вашу предыдущую оплату по QR — повторите через несколько секунд.",
      });
    }
    if (code === "qr_too_many_open_invoices") {
      return t("kgspay.err_qr_too_many", {
        defaultValue: "Слишком много открытых QR-кодов. Подождите несколько минут и попробуйте снова.",
      });
    }
    if (code === "qr_request_failed" || code === "qr_config_error") {
      return t("kgspay.err_qr_unavailable", {
        defaultValue: "Оплата по QR сейчас недоступна. Попробуйте позже или выберите другой способ.",
      });
    }
    return t("topup.err_payment_unavailable", {
      defaultValue:
        "Не удалось открыть страницу оплаты. Попробуйте ещё раз через минуту или выберите другой способ оплаты.",
    });
  };

  /**
   * Оплата картой: уходим на страницу банка. Валюта решает, какого.
   * method — способ, выбранный в окне оплаты сомами (только KGS).
   */
  const startCardPurchase = async (pkg: Pkg, payCurrency: "KGS" | "RUB", method?: KgsMethodKey) => {
    if (buyingId != null) return;
    // Окно выбора закрыли, пока шёл запрос: человек передумал, и уводить его
    // на страницу банка или показывать ошибку уже некуда. Сам платёж остаётся
    // на сервере — к нему вернёт повторный клик или баннер «продолжить оплату».
    const session = kgsSession.current;
    const dismissed = () => Boolean(method) && session !== kgsSession.current;
    // Выбор способа выключили, пока вкладка была открыта: платим как раньше,
    // без способа, — уже после того, как этот запрос отпустит кнопки.
    let retryPlain = false;
    // Уходим на страницу банка — кнопка способа крутится до самого перехода,
    // чтобы за эти полсекунды нельзя было создать второй платёж другим способом.
    let leaving = false;
    setBuyingId(pkg.id);
    setError("");
    if (method) {
      setKgsBusy(method);
      setKgsError("");
    }
    try {
      const res = await fetchData<PurchaseAnswer | QrInvoice>(
        "plans/purchase/",
        "POST",
        // full_price: окно не разбирает ответ «скидка закреплена за другой
        // открытой оплатой» (409) — в этом редком случае банк попросит полную
        // цену. Обычно сумма совпадает с показанной (со скидкой, если она есть).
        {
          package_id: pkg.id,
          pay_currency: payCurrency,
          ...(method ? { method, full_price: true } : {}),
          ...(returnTo ? { return_to: returnTo } : {}),
        },
        true
      );
      if (dismissed()) return;
      if (!res?.ok) {
        if (method && res?.error === "method_unavailable") {
          // Список способов во вкладке устарел (его меняют в админке без
          // выкладки). Берём свежий: если выбора больше нет — платим как
          // раньше; если есть — окно перерисуется с тем, что доступно.
          const fresh = await refreshKgsMethods();
          if (dismissed()) return;
          if (fresh.length === 0) {
            retryPlain = true;
            return;
          }
        }
        if (method) setKgsError(kgsPurchaseError(res?.status, res?.error));
        else {
          // Сетевой сбой и технические ответы («Failed to fetch», «HTTP 502»)
          // человеку во время оплаты не показываем — только понятный текст.
          const raw = String(res?.error || "");
          const technical = !raw || /failed to fetch|networkerror|load failed|^http \d|<html|timeout|internal server/i.test(raw);
          setError(technical ? t("topup.purchase_error", { defaultValue: "Не удалось начать оплату" }) : raw);
        }
        return;
      }
      if (isQrInvoice(res.data)) {
        // Единый QR: страницы банка нет — показываем свой экран с кодом.
        // Номер заказа запоминаем: вернувшись из приложения банка на
        // перезагруженную страницу, человек должен увидеть «Оплачено».
        saveQrSession({ order_id: res.data.order_id, package_name: pkg.name });
        qrPaid.current = false;
        closeKgsChooser();
        setQrCheckout({ pkg, initial: res.data });
        return;
      }
      const d = (res.data || {}) as PurchaseAnswer;
      const url = d.payment_url || d.redirect_url || d.url || d.checkout_url;
      if (url && typeof url === "string") {
        leaving = true;
        window.location.href = url;
        return;
      }
      // No URL returned (e.g. instant credit / sandbox) — refresh balance and close.
      try { window.dispatchEvent(new CustomEvent("balance:refresh")); } catch {}
      closeKgsChooser();
      onClose();
    } catch {
      const text = t("topup.purchase_error", { defaultValue: "Не удалось начать оплату" });
      if (dismissed()) return;
      if (method) setKgsError(text);
      else setError(text);
    } finally {
      setBuyingId(null);
      // Закрытое окно своё состояние уже сбросило — чужое не трогаем.
      if (method && !leaving && !dismissed()) setKgsBusy(null);
      if (retryPlain) {
        // Последним в finally: кнопки уже отпущены, новая оплата займёт их заново.
        closeKgsChooser();
        void startCardPurchase(pkg, "KGS");
      }
    }
  };

  const recommended = recommendPackage(packages, need?.missing);
  const fitsKey = recommendLabelKey(need);

  if (qrCheckout) {
    // Экран оплаты по единому QR. Модалка на экране одна — свою прячем.
    return (
      <QrCheckoutModal
        open
        pkg={qrCheckout.pkg}
        initial={qrCheckout.initial}
        // В этом окне цены всегда полные (скидки «при уходе» тут нет), и
        // покупка уходит с full_price — новый QR создаётся так же.
        fullPrice
        onPaid={() => {
          qrPaid.current = true;
        }}
        onOtherMethod={() => {
          const pkg = qrCheckout.pkg;
          setQrCheckout(null);
          openKgsChooser(pkg);
        }}
        onClose={() => {
          setQrCheckout(null);
          // Закрыли экран «Оплачено» — пополнение завершено, закрываем всё.
          // Закрыли неоплаченный QR — возвращаемся к пакетам: счёт жив, и
          // повторный клик по тому же пакету вернёт тот же код.
          if (qrPaid.current) {
            qrPaid.current = false;
            closeKgsChooser();
            onClose();
          }
        }}
      />
    );
  }

  if (qrReturn.state !== "none" && !kgsPick && !checkout) {
    // Вернулись из приложения банка на перезагруженную страницу. В чате и
    // студиях баннеру «незавершённая оплата» места нет, поэтому экран QR
    // открываем сразу — даже если само окно пополнения закрыто: оплатившему
    // он покажет «Оплачено», не успевшему — тот же код с настоящим сроком.
    return (
      <QrCheckoutModal
        open
        resumeOrderId={qrReturn.state === "open" ? qrReturn.orderId : qrReturn.invoice.order_id}
        onClose={dismissQrReturn}
      />
    );
  }

  if (kgsPick && !checkout) {
    // То же правило, что и с окном крипты ниже: модалка на экране одна.
    return (
      <KgsMethodModal
        open
        methods={kgsMethods}
        packageName={kgsPick.name}
        // Способ выбирают для оплаты в сомах — и сумма здесь всегда в сомах,
        // даже если на витрине доллары (сюда приходят и из окна крипты).
        priceLabel={formatPrice(somPrice(kgsPick), "KGS", t("topup.som", { defaultValue: "сом" }))}
        busyKey={kgsBusy}
        error={kgsError}
        onPick={onKgsPick}
        onClose={closeKgsChooser}
      />
    );
  }

  if (checkout) {
    // Две модалки одновременно ломают друг другу Escape и блокировку
    // прокрутки — свою прячем, пока открыт экран оплаты.
    return (
      <CryptoCheckoutModal
        open
        pkg={checkout}
        // Крипта личной скидки не получает, а акцию — да.
        priceKgs={salePriceNow(fresh(checkout), clock)}
        priceLabel={format(salePriceNow(fresh(checkout), clock), t("topup.som", { defaultValue: "сом" }))}
        currencies={crypto.currencies}
        onCardPurchase={(payCurrency) => {
          const pkg = checkout;
          setCheckout(null);
          // «Карта · сом» из окна крипты — та же оплата в сомах: ведём через
          // тот же выбор способа.
          if (payCurrency === "KGS" && kgsMethods.length > 0) {
            openKgsChooser(pkg);
            return;
          }
          void startCardPurchase(pkg, payCurrency);
        }}
        onPaid={() => {
          setCheckout(null);
          onClose();
        }}
        onClose={() => setCheckout(null)}
      />
    );
  }

  return (
    // На телефоне окно во весь экран: иначе «Купить» уходила под край рамки.
    <Modal title={t("topup.title", { defaultValue: "Выберите пакет кредитов" })} open={open} onClose={onClose} size="lg" mobileFull>
      <div className="flex flex-col gap-3 sm:gap-4 sm:p-2">
        {/* Клиент 05.11.2026: длинное вступление съедало экран, до первого
            пакета приходилось листать. Теперь одна строка и сразу карусель —
            та же, что на тарифах мультстудии. */}
        <PackagePickerHead
          need={need}
          showTitle={false}
          switcher={<CurrencySwitch value={currency} onChange={setCurrency} cryptoEnabled={cryptoEnabled} />}
        />
        {discount && (
          <DiscountBanner
            percent={discount.percent}
            secondsLeft={secondsLeft}
            source={discount.source}
            code={discount.code}
            kgsOnly={currency !== "KGS"}
          />
        )}

        {loading && (
          <div className="py-10 text-center text-muted">{t("common.loading", { defaultValue: "Загрузка..." })}</div>
        )}
        {error && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-300 text-sm px-3 py-2">
            {error}
          </div>
        )}
        {!loading && packages.length === 0 && !error && (
          <div className="py-10 text-center text-muted">{t("topup.empty", { defaultValue: "Пакеты пока недоступны" })}</div>
        )}
        {!loading && (
          <PackageCarousel
            packages={packages}
            startId={recommended?.id ?? null}
            recommendLabel={fitsKey ? t(fitsKey, { defaultValue: "Хватит на текущую генерацию" }) : undefined}
            price={(p) => {
              // Личная скидка — только при оплате в сомах; акция — в любой валюте.
              const sp = shownPrice(p, clock, discount && currency === "KGS" ? discount.percent : null);
              const som = t("topup.som", { defaultValue: "сом" });
              return (
                <>
                  {sp.toPay < sp.list ? (
                    <span className="inline-flex flex-wrap items-baseline gap-x-2">
                      <span className="text-base font-semibold text-muted line-through">
                        <span className="sr-only">{saleLabels.old}: </span>
                        {format(sp.list, som)}
                      </span>
                      <span>
                        <span className="sr-only">{saleLabels.now}: </span>
                        {format(sp.toPay, som)}
                      </span>
                    </span>
                  ) : (
                    format(sp.list, som)
                  )}
                  {sp.via === "sale" && sp.saleEndsAt !== null && sp.percent !== null && (
                    <span className="mt-1 block">
                      <SaleCountdown percent={sp.percent} endsAt={sp.saleEndsAt} align="start" />
                    </span>
                  )}
                </>
              );
            }}
            value={(p) => {
              const v = valueById[String(p.id)] || {};
              const rows: string[] = [];
              // Пришли с конкретной генерации: сколько ещё таких выйдет — по её
              // настоящей цене (модель, качество, длительность).
              if (need && need.cost > 0) {
                const times = Math.floor(packageCredits(p) / need.cost);
                if (times >= 1) {
                  rows.push(t("pkg_picker.runs_like", { count: times, defaultValue: "{{count}} таких генераций" }));
                }
              }
              if (v.text) {
                rows.push(t("packages.value_text", { count: v.text.count, defaultValue: "💬 До {{count}} обычных запросов" }));
              }
              if (v.image) {
                rows.push(t("packages.value_image", { count: v.image.count, defaultValue: "🎨 До {{count}} изображений" }));
              }
              if (v.video) {
                rows.push(t("packages.value_video", { count: v.video.count, defaultValue: "🎬 До {{count}} видео" }));
              }
              if (v.document) {
                rows.push(
                  t("packages.value_document", { count: v.document.count, defaultValue: "📄 До {{count}} страниц перевода" })
                );
              }
              return rows.length ? { title: t("packages.value_title", { defaultValue: "Примерно хватит на" }), rows } : null;
            }}
            buyLabel={(p) =>
              buyingId === p.id
                ? t("common.processing", { defaultValue: "Обработка..." })
                : t("pkg_picker.buy", { defaultValue: "Купить" })
            }
            onBuy={(p) => void purchase(p)}
            busy={buyingId != null}
          />
        )}
      </div>
    </Modal>
  );
}
