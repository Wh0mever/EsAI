"use client";

import "@/assets/style.scss";
import { useEffect, useMemo, useState } from "react";
import TokenPackages from "@/components/pricing/TokenPackages";
import PayAsYouGoBanner from "@/components/pricing/PayAsYouGoBanner";
import WhatsEnoughCalculator from "@/components/pricing/WhatsEnoughCalculator";
import CollapsibleCreditsExplainer from "@/components/pricing/CollapsibleCreditsExplainer";
import ExitDiscountPopup from "@/components/pricing/ExitDiscountPopup";
import DiscountBanner from "@/components/pricing/DiscountBanner";
import CurrencySwitch from "@/components/pricing/CurrencySwitch";
import Breadcrumb from "@/components/global/AnimatedCircleBg";
import Link from "next/link";
import { useTranslation } from "react-i18next";
import { useExitDiscount } from "@/hooks/useExitDiscount";
import { useCurrency } from "@/hooks/useCurrency";
import { trackFunnel } from "@/tools/funnel";
import { safeReturnPath } from "@/tools/returnPath";
import { ensureAccess, fetchData } from "@/tools/fetchData";
import SubscriptionPlans from "@/components/pricing/SubscriptionPlans";
import type { SubsResponse } from "@/lib/subscriptions";

export default function Pricing() {

	// Счётчик воронки: сколько людей вообще дошло до тарифов.
	useEffect(() => {
		trackFunnel("pricing_view");
	}, []);
	const { t } = useTranslation("common");
	const [paymentInProgress, setPaymentInProgress] = useState(false);
	// Пришли из раздела по напоминанию о кредитах (?from=/chat) — после оплаты вернуть туда.
	// Читаем один раз при создании: на сервере адреса нет, а нужен он только по нажатию «Купить».
	const [fromPath] = useState<string | undefined>(() =>
		typeof window === "undefined"
			? undefined
			: safeReturnPath(new URLSearchParams(window.location.search).get("from")) || undefined,
	);
	const [claiming, setClaiming] = useState(false);
	// Подписки (core/subscriptions): тарифы, если продажа открыта, и своя подписка.
	// Пока режим «выключено», ответ пустой и блока на странице нет.
	const [subs, setSubs] = useState<SubsResponse | null>(null);
	const [subsAuthed, setSubsAuthed] = useState(false);
	// Ответ о подписках пришёл (любой): до него держим место под блок, после — нет.
	const [subsDone, setSubsDone] = useState(false);
	// Перечитать подписки: после оплаты по QR на этой же странице блок должен показать
	// новую подписку, а не прежнее «нет подписки».
	const [subsVersion, setSubsVersion] = useState(0);
	useEffect(() => {
		let alive = true;
		void (async () => {
			const authed = await ensureAccess();
			const res = await fetchData<SubsResponse>("subscriptions/", "GET", null, authed);
			if (!alive) return;
			setSubsAuthed(authed);
			if (res.ok && res.data && typeof res.data === "object") setSubs(res.data);
			setSubsDone(true);
		})().catch(() => setSubsDone(true));
		return () => {
			alive = false;
		};
	}, [subsVersion]);
	const subsShown = Boolean(subs && (subs.visible || subs.current));
	// Тарифы подписки продаются — переключатель валюты встаёт над ними: цены на
	// карточках подписки и способ оплаты тоже зависят от валюты (Fara 09.12: рубли).
	const switchOnTop = Boolean(subs?.visible && subs.plans?.length);
	// Переключатель валют KGS/RUB (задача клиента: показ цен для ЮKassa) —
	// приоритет: ручной выбор > авто-детект по геолокации IP > KGS. См.
	// next/src/hooks/useCurrency.ts. currency/convert прокидываются в
	// TokenPackages и в подписки — цены на /pricing есть только там.
	const { currency, setCurrency, convert, format, cryptoEnabled, rate, kgsMethods } = useCurrency();
	// Скидка «при уходе» списывается только при оплате в сомах: рубли (ЮKassa)
	// и крипта на бэкенде идут без неё. Поэтому и попап предлагаем только тем,
	// кто платит в сомах, — иначе обещаем цену, которую не спишут.
	const discountApplies = currency === "KGS";
	const { active, showPopup, popupOffer, deviceKey, claim, dismiss, secondsLeft } =
		useExitDiscount(paymentInProgress, discountApplies);

	const popupMinutesLeft = useMemo(() => {
		if (!popupOffer?.expires_at) return null;
		// Math.round (не ceil): при show() сервер ставит РОВНО EXIT_DISCOUNT_MINUTES,
		// но сетевая задержка между ответом и этим рендером на пару сотен мс —
		// ceil() на 900001мс уже даёт 16 вместо честных 15. round не поддаётся
		// такой погрешности (это только текст в попапе; реальный отсчёт и гейт
		// оплаты по-прежнему считаются в секундах из expires_at на сервере).
		return Math.max(0, Math.round((new Date(popupOffer.expires_at).getTime() - Date.now()) / 60000));
	}, [popupOffer]);

	const handleClaim = async () => {
		if (claiming) return;
		setClaiming(true);
		try {
			await claim();
		} finally {
			setClaiming(false);
		}
	};

	return (
		<main className="pt-32 sm:pt-48 lg:pt-64 overflow-hidden relative">
			<Breadcrumb />

			{/* format — от переключателя валюты страницы, иначе «Старт от» отстаёт от карточек */}
			<PayAsYouGoBanner format={format} subscriptions={subs ? Boolean(subs.visible) : null} />

			{active && secondsLeft > 0 && (
				// Скидка «при уходе» — минуты (мм:сс), по промокоду — дни («6 дн. 23 ч»).
				<DiscountBanner
					variant="strip"
					percent={active.percent}
					secondsLeft={secondsLeft}
					source={active.source === "promo" ? "promo" : "exit"}
					code={active.code}
					kgsOnly={!discountApplies}
				/>
			)}

			<ExitDiscountPopup
				open={showPopup}
				percent={popupOffer?.percent ?? null}
				minutesLeft={popupMinutesLeft}
				claiming={claiming}
				onClaim={handleClaim}
				onDecline={dismiss}
			/>

			{subs === null && !subsDone && (
				// Подписки грузятся в браузере и встают НАД пакетами. Без места под них
				// страница прыгала на ~1000 px через секунду после загрузки (CLS 0.5),
				// и палец попадал не в тот пакет (аудит 22.12.2026).
				<div aria-hidden className="mx-auto mb-8 mt-4 flex min-h-[1040px] max-w-6xl flex-col items-center gap-4 px-4 sm:min-h-[1010px]">
					<div className="h-10 w-64 animate-pulse rounded-xl bg-surface-2/60" />
					<div className="h-6 w-40 animate-pulse rounded-full bg-surface-2/50" />
					<div className="h-12 w-full max-w-xl animate-pulse rounded-2xl bg-surface-2/50" />
					<div className="mt-4 grid w-full gap-4 md:grid-cols-3">
						{[0, 1, 2].map((i) => (
							<div key={i} className="h-56 animate-pulse rounded-3xl border border-border/40 bg-surface-2/40 md:h-[520px]" />
						))}
					</div>
				</div>
			)}

			{switchOnTop && (
				<div className="mt-4 flex justify-center px-4">
					<CurrencySwitch value={currency} onChange={setCurrency} cryptoEnabled={cryptoEnabled} />
				</div>
			)}

			{subs && subsShown && (
				<div className="mb-8 mt-4">
					<SubscriptionPlans
						data={subs}
						authed={subsAuthed}
						returnTo={fromPath}
						currency={currency}
						rubRate={rate}
						kgsMethods={kgsMethods}
						onPaid={() => setSubsVersion((v) => v + 1)}
						onPaymentUi={setPaymentInProgress}
					/>
				</div>
			)}

			<div className="flex flex-col items-center gap-3">
				{subs?.visible && (
					<h2 className="px-4 text-center text-2xl font-bold text-foreground sm:text-3xl">
						{t("subscriptions.packages_heading", { defaultValue: "Или пакеты кредитов — разово и не сгорают" })}
					</h2>
				)}
				{!switchOnTop && (
					<CurrencySwitch
						value={currency}
						onChange={setCurrency}
						cryptoEnabled={cryptoEnabled}
						className="mb-1"
					/>
				)}

				<TokenPackages
					returnTo={fromPath}
					discountPercent={active && secondsLeft > 0 ? active.percent : null}
					deviceKey={deviceKey}
					currency={currency}
					convert={convert}
					format={format}
					onPurchaseStart={() => setPaymentInProgress(true)}
					onPurchaseEnd={() => setPaymentInProgress(false)}
				/>

				{/* Кредиты не сгорают — инфо-строка сразу под тарифами */}
				<p className="text-center text-sm text-muted px-4 -mt-4">
					💡{" "}
					<span className="text-accent-strong font-semibold">
						{t("packages.no_expiry_highlight", { defaultValue: "Кредиты не сгорают" })}
					</span>
					. {t("packages.no_expiry_rest", { defaultValue: "Используйте их в любое удобное время." })}
				</p>

				{/* На что хватит? — интерактивный калькулятор по сценарию использования (п.14 ТЗ) */}
				<WhatsEnoughCalculator />

				{/* Как списываются кредиты — короткое объяснение + раскрывающаяся
				    таблица по моделям (принцип ТЗ: не выводить большую таблицу
				    по умолчанию) */}
				<CollapsibleCreditsExplainer />

				{/* Referral program promo */}
				<div className="lg:px-40 px-6 w-full">
					<div className="mt-4 rounded-2xl border border-border bg-surface-2 p-6 flex flex-col gap-3">
						<h3 className="text-2xl font-semibold text-foreground">
							{t("pricing_referral.referral_title", { defaultValue: "Реферальная программа EsAI" })}
						</h3>
						<p className="text-muted">
							{t("pricing_referral.referral_subtitle", {
								defaultValue: "Расширьте ваши возможности с нашей реферальной программой.",
							})}
						</p>
						<p className="text-muted">
							{t("pricing_referral.referral_desc", {
								defaultValue:
									"Приглашайте друзей по своей ссылке и получайте процент кредитов с каждого их пополнения — пожизненно.",
							})}
						</p>
						<div>
							<Link
								href="/referral"
								className="inline-block mt-1 px-4 py-2 rounded-lg bg-accent text-on-accent font-semibold hover:bg-accent-strong transition-colors"
							>
								{t("pricing_referral.referral_more", { defaultValue: "Узнать подробнее" })}
							</Link>
						</div>
					</div>
				</div>

				<div className="lg:px-40 px-10 py-10 flex flex-col items-center w-full gap-2 z-10">
					<h3 className="text-foreground">{t("packages.questions", { defaultValue: "Остались вопросы?" })}</h3>
					<Link href="/faq" className="text-accent-strong hover:text-accent duration-300 mt-3">
						{t("packages.questions_link", { defaultValue: "Перейти в FAQ" })}
					</Link>
				</div>
			</div>
		</main>
	);
}
