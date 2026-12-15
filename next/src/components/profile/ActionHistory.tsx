"use client";

/**
 * «История действий» в профиле (Fara, 10.12.2026): за что списались кредиты,
 * за что начислились и какие генерации не получились — с причиной и честным
 * «кредиты не списаны». Данные — GET /api/plans/history/ (plans/history.py):
 * строки журнала кредитов плюс генерации, которые ничего не стоили.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import {
	FiActivity,
	FiAlertCircle,
	FiAperture,
	FiArrowDownLeft,
	FiArrowUpRight,
	FiClock,
	FiGift,
	FiImage,
	FiLayers,
	FiMessageSquare,
	FiMic,
	FiMusic,
	FiRefreshCw,
	FiRepeat,
	FiRotateCcw,
	FiShield,
	FiShoppingCart,
	FiTag,
	FiUser,
	FiVideo,
	FiVolume2,
} from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { useCreditMoney } from "@/hooks/useCreditMoney";

type Filter = "all" | "spend" | "income" | "failed";
const FILTERS: Filter[] = ["all", "spend", "income", "failed"];

export type HistoryItem = {
	id: string;
	at: string;
	source: "credits" | "generation";
	kind: string;
	area: string;
	status: "done" | "failed" | "running";
	credits: number;
	balance_after?: number;
	planned?: number;
	error?: string | null;
	title?: string;
	model?: string;
	text?: string;
	tool?: string;
	note?: string;
	bonus?: number;
	chars?: number;
	seconds?: number;
	percent?: number;
	count?: number;
	since?: string;
	/** Денежный эквивалент, записанный сервером в момент списания (ТЗ Fara 03.12.2026):
	 *  своя валюта и свой курс; только у строк списания, у старых строк его нет. */
	money?: { cur: "KGS" | "RUB" | "USD"; lo: number; hi: number } | null;
};

type Summary = { days: number; spent: number; received: number; failed: number };
type Page = { items: HistoryItem[]; next: string | null; summary?: Summary };
/** Загруженная лента одного запроса: по key видно, к какому фильтру, языку и поколению она относится. */
type Loaded = { key: string; items: HistoryItem[]; next: string | null; summary: Summary | null; failed: boolean };
/** «Показать ещё» одной ленты: запрос, ушедший до смены фильтра, сюда уже не пишет. */
type More = { key: string; loading: boolean; failed: boolean };

const EMPTY: HistoryItem[] = [];
const NO_MORE: More = { key: "", loading: false, failed: false };
const HEADING_ID = "history-title";

/** Локаль дат и чисел. Кыргызской в Intl браузеров нет: без запасной взялся бы язык браузера. */
export type Locale = string | string[];
const LOCALES: Record<string, string[]> = { ru: ["ru-RU"], en: ["en-US"], kg: ["ky-KG", "ru-RU"] };

export const rowDomId = (id: string) => `history-row-${id}`;

function historyUrl(filter: Filter, lang: string, cursor: string | null): string {
	const params = new URLSearchParams({ filter, limit: "30", lang });
	if (cursor) params.set("cursor", cursor);
	return `plans/history/?${params.toString()}`;
}

function pageOk(data: Page | null | undefined): data is Page {
	return !!data && Array.isArray(data.items);
}

type Formats = {
	day: Intl.DateTimeFormat;
	dayYear: Intl.DateTimeFormat;
	short: Intl.DateTimeFormat;
	time: Intl.DateTimeFormat;
	num: Intl.NumberFormat;
};

function makeFormats(locale: Locale): Formats {
	return {
		day: new Intl.DateTimeFormat(locale, { day: "numeric", month: "long" }),
		dayYear: new Intl.DateTimeFormat(locale, { day: "numeric", month: "long", year: "numeric" }),
		short: new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" }),
		time: new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" }),
		num: new Intl.NumberFormat(locale),
	};
}

const KIND_ICONS: Record<string, IconType> = {
	chat: FiMessageSquare,
	stt: FiMic,
	video: FiVideo,
	image: FiImage,
	keyframe: FiAperture,
	tryon: FiAperture,
	character: FiUser,
	voice: FiMic,
	music: FiMusic,
	sfx: FiVolume2,
	merge: FiLayers,
	purchase: FiShoppingCart,
	bonus: FiGift,
	welcome: FiGift,
	daily_bonus: FiGift,
	referral: FiGift,
	promo: FiTag,
	creator_credit: FiGift,
	transfer_in: FiArrowDownLeft,
	transfer_out: FiArrowUpRight,
	refund: FiRotateCcw,
	referral_clawback: FiRotateCcw,
	admin: FiShield,
	account_merge_in: FiArrowDownLeft,
	account_merge_out: FiArrowUpRight,
	subscription: FiRepeat,
	subscription_expire: FiClock,
};

/** Ключ дня в местном времени человека: строки группируются под «Сегодня», «Вчера», дату. */
function dayKey(d: Date): string {
	return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}

/** «−37» с настоящим минусом, «+500», «0». */
export function signed(n: number, locale: Locale | Intl.NumberFormat): string {
	const nf = locale instanceof Intl.NumberFormat ? locale : new Intl.NumberFormat(locale);
	const abs = nf.format(Math.abs(n));
	if (n < 0) return `−${abs}`;
	if (n > 0) return `+${abs}`;
	return "0";
}

export default function ActionHistory() {
	const { t, i18n, ready } = useTranslation("history", { useSuspense: false });
	// Названия инструментов Creative Studio. Лента их не ждёт: до загрузки строка просто без названия.
	useTranslation("creative", { useSuspense: false });
	const lang = (i18n.resolvedLanguage || i18n.language || "ru").slice(0, 2);
	const locale = LOCALES[lang] || LOCALES.ru;
	const fmt = useMemo(() => makeFormats(locale), [locale]);
	// Эквивалент в деньгах — из самой записи, по нынешнему курсу не пересчитываем.
	const { stored } = useCreditMoney();

	const [filter, setFilter] = useState<Filter>("all");
	// Поколение запроса растёт при каждом выборе фильтра и «Повторить»: вернувшись на прежний
	// фильтр, человек не видит его старые страницы, а дозагрузка не дописывает к ним чужое.
	const [generation, setGeneration] = useState(0);
	const key = `${filter}|${lang}|${generation}`;
	const [loaded, setLoaded] = useState<Loaded | null>(null);
	const [more, setMore] = useState<More>(NO_MORE);
	// Куда перевести фокус, когда лента обновится: кнопка «Показать ещё» и «Повторить»
	// исчезают, и без этого фокус клавиатуры улетал в начало страницы.
	const focusTarget = useRef<string | null>(null);

	useEffect(() => {
		let cancelled = false;
		fetchData<Page>(historyUrl(filter, lang, null), "get", null, true).then((res) => {
			if (cancelled) return;
			const ok = res.ok && pageOk(res.data);
			setLoaded((prev) => ({
				key,
				items: ok ? res.data!.items : [],
				next: ok ? res.data!.next || null : null,
				summary: (ok && res.data!.summary) || prev?.summary || null,
				failed: !ok,
			}));
		});
		return () => {
			cancelled = true;
		};
	}, [filter, lang, key]);

	const current = loaded && loaded.key === key ? loaded : null;
	const items = current?.items ?? EMPTY;
	const next = current?.next ?? null;
	// Итог за 30 дней от фильтра не зависит: пока грузится другой фильтр, остаётся прежний.
	const summary = loaded?.summary ?? null;
	const loading = !current;
	const failed = !!current?.failed;
	const moreLoading = more.key === key && more.loading;
	const moreFailed = more.key === key && more.failed;

	useEffect(() => {
		const target = focusTarget.current;
		if (!target || !current) return;
		focusTarget.current = null;
		document.getElementById(target)?.focus();
	}, [current]);

	const chooseFilter = (f: Filter) => {
		if (f === filter) return;
		setFilter(f);
		setGeneration((g) => g + 1);
	};

	const retry = () => {
		focusTarget.current = HEADING_ID;
		setGeneration((g) => g + 1);
	};

	const loadMore = async () => {
		if (!next || moreLoading) return;
		const k = key;
		const cursor = next;
		setMore({ key: k, loading: true, failed: false });
		const res = await fetchData<Page>(historyUrl(filter, lang, cursor), "get", null, true);
		const ok = res.ok && pageOk(res.data);
		setMore((m) => (m.key === k ? { key: k, loading: false, failed: !ok } : m));
		if (!ok) return;
		const page = res.data!;
		if (page.items[0]) focusTarget.current = rowDomId(page.items[0].id);
		// Страница дописывается только к той ленте, для которой её просили: после смены
		// фильтра или обновления первой страницы она чужая (иначе в ленте вышла бы дыра).
		setLoaded((prev) =>
			prev && prev.key === k && prev.next === cursor
				? { ...prev, items: [...prev.items, ...page.items], next: page.next || null }
				: prev,
		);
	};

	const groups = useMemo(() => {
		const today = new Date();
		const yesterday = new Date(today);
		yesterday.setDate(today.getDate() - 1);
		const out: { key: string; label: string; items: HistoryItem[] }[] = [];
		for (const item of items) {
			const at = new Date(item.at);
			const day = dayKey(at);
			let group = out[out.length - 1];
			if (!group || group.key !== day) {
				const label =
					day === dayKey(today)
						? t("history:day.today")
						: day === dayKey(yesterday)
							? t("history:day.yesterday")
							: (at.getFullYear() === today.getFullYear() ? fmt.day : fmt.dayYear).format(at);
				group = { key: day, label, items: [] };
				out.push(group);
			}
			group.items.push(item);
		}
		return out;
	}, [items, fmt, t]);

	if (!ready) {
		return <section className="rounded-2xl border border-border bg-surface p-6 min-h-40" aria-busy="true" />;
	}

	const unit = t("history:credits.unit");
	const historyNote = t("money.history_note", { ns: "common" });
	const hasMoney = items.some((item) => !!stored(item.money));
	const live = loading || moreLoading ? t("history:loading") : failed || moreFailed ? t("history:load_error") : "";

	return (
		<section
			id="history"
			aria-labelledby={HEADING_ID}
			className="rounded-2xl border border-border bg-surface p-4 sm:p-6 flex flex-col gap-4"
		>
			<header className="flex flex-col gap-1">
				<h2 id={HEADING_ID} tabIndex={-1} className="text-xl font-bold text-foreground outline-none">
					{t("history:title")}
				</h2>
				<p className="text-sm text-muted">{t("history:subtitle")}</p>
				{/* Суммы «≈ …» в строках — в валюте и по курсу на момент операции. */}
				{hasMoney && <p className="text-xs text-muted-2">≈ … — {historyNote}</p>}
			</header>

			{/* Одна постоянная «живая» область: экранный диктор объявляет загрузку и ошибку. */}
			<p className="sr-only" role="status" aria-live="polite">
				{live}
			</p>

			{summary && (
				<div className="flex flex-col gap-2">
					<p className="text-xs text-muted">{t("history:summary.title", { days: summary.days })}</p>
					<dl className="grid grid-cols-3 gap-2">
						<SummaryTile label={t("history:summary.spent")} value={`${fmt.num.format(summary.spent)} ${unit}`} />
						<SummaryTile label={t("history:summary.received")} value={`${fmt.num.format(summary.received)} ${unit}`} />
						<SummaryTile
							label={t("history:summary.failed")}
							value={fmt.num.format(summary.failed)}
							hint={summary.failed > 0 ? t("history:summary.failed_note") : undefined}
						/>
					</dl>
				</div>
			)}

			<div role="group" aria-label={t("history:filters.label")} className="flex flex-wrap gap-2">
				{FILTERS.map((f) => (
					<button
						key={f}
						type="button"
						aria-pressed={filter === f}
						onClick={() => chooseFilter(f)}
						className={`px-3 py-1.5 rounded-full text-sm border transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground ${
							filter === f
								? "bg-accent text-on-accent border-accent font-semibold"
								: "border-border text-muted hover:text-foreground hover:border-border-strong"
						}`}
					>
						{t(`history:filters.${f}`)}
					</button>
				))}
			</div>

			{loading && <p className="text-sm text-muted py-6 text-center">{t("history:loading")}</p>}

			{!loading && failed && (
				<div className="flex items-center justify-center gap-3 py-6 text-sm">
					<span className="text-status-fail">{t("history:load_error")}</span>
					<button type="button" onClick={retry} className="underline text-foreground">
						{t("history:retry")}
					</button>
				</div>
			)}

			{!loading && !failed && items.length === 0 && (
				<p className="text-sm text-muted py-6 text-center">
					{filter === "all" ? t("history:empty") : t("history:empty_filtered")}
				</p>
			)}

			{groups.map((group) => (
				<div key={group.key} className="flex flex-col gap-1">
					<h3 className="text-xs font-semibold uppercase tracking-wide text-muted px-1">{group.label}</h3>
					<ul className="flex flex-col divide-y divide-border rounded-xl border border-border bg-background/40">
						{group.items.map((item) => (
							<HistoryRow
								key={item.id}
								item={item}
								t={t}
								fmt={fmt}
								money={stored(item.money)}
								moneyNote={historyNote}
							/>
						))}
					</ul>
				</div>
			))}

			{next && (
				<div className="flex flex-col items-center gap-2">
					{moreFailed && <p className="text-sm text-status-fail">{t("history:load_error")}</p>}
					{/* aria-disabled, а не disabled: заблокированная кнопка теряет фокус клавиатуры. */}
					<button
						type="button"
						onClick={loadMore}
						aria-disabled={moreLoading}
						className="px-5 py-2 rounded-full border border-border text-sm text-foreground hover:border-accent/60 aria-disabled:opacity-60 aria-disabled:cursor-wait focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
					>
						{moreLoading ? t("history:loading") : moreFailed ? t("history:retry") : t("history:more")}
					</button>
				</div>
			)}
		</section>
	);
}

function SummaryTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
	return (
		<div className="rounded-xl border border-border bg-background/40 px-3 py-2 min-w-0">
			<dt className="text-xs leading-tight text-muted break-words">{label}</dt>
			<dd className="mt-0.5 text-base sm:text-lg font-bold leading-tight text-foreground break-words tabular-nums">
				{value}
			</dd>
			{hint && <dd className="mt-0.5 text-[11px] leading-tight text-muted">{hint}</dd>}
		</div>
	);
}

type TFn = (key: string, options?: Record<string, unknown>) => string;

/** Подпись строки: «Видео · Выпускной», «Покупка кредитов · Старт», инструмент Creative Studio. */
export function rowTitle(item: HistoryItem, t: TFn): string {
	const kind = t(`history:kind.${item.kind}`, { defaultValue: t("history:kind.other") });
	const tool = item.tool ? t(`creative:tools.${item.tool}.name`, { defaultValue: "" }) : "";
	const extra = item.title || tool;
	return extra ? `${kind} · ${extra}` : kind;
}

/** Раздел сайта для строки; кошелёк и «прочее» не подписываются, незнакомый — тоже (не сырой ключ). */
export function areaLabel(area: string | undefined, t: TFn): string {
	if (!area || area === "wallet" || area === "other") return "";
	return t(`history:area.${area}`, { defaultValue: "" });
}

function HistoryRow({
	item,
	t,
	fmt,
	money,
	moneyNote,
}: {
	item: HistoryItem;
	t: TFn;
	fmt: Formats;
	/** «≈ 38 сом» из записи операции; null — эквивалента нет (старая строка, начисление). */
	money: string | null;
	moneyNote: string;
}) {
	const Icon = KIND_ICONS[item.kind] || FiActivity;
	const unit = t("history:credits.unit");
	const num = (n: number) => fmt.num.format(n);
	const isFailed = item.status === "failed";
	const isRunning = item.status === "running";
	const free = item.status === "done" && item.credits === 0;

	const details: string[] = [];
	const area = areaLabel(item.area, t);
	if (area) details.push(area);
	if (item.model) details.push(item.model);
	if (item.chars) details.push(t("history:credits.chars", { n: num(item.chars) }));
	if (item.seconds) details.push(t("history:credits.seconds", { n: num(item.seconds) }));
	if (item.percent) details.push(t("history:credits.percent", { n: num(item.percent) }));
	// Склеенные ежедневные бонусы — за несколько дней: с какого дня, видно прямо в строке.
	if (item.count && item.count > 1 && item.since) {
		details.push(t("history:credits.since", { date: fmt.short.format(new Date(item.since)) }));
	}

	let creditsClass = "text-foreground";
	if (item.credits > 0) creditsClass = "text-status-ok";
	if (item.credits === 0) creditsClass = "text-muted";

	// «В работе», «Кредиты не списаны», «Бесплатно», «Стоило бы»: на телефоне — под текстом
	// строки, на широком экране — под суммой (иначе колонка текста на телефоне слишком узкая).
	const status: React.ReactNode[] = [];
	if (isRunning) status.push(<span key="run" className="text-status-progress">{t("history:status.running")}</span>);
	if (isFailed) status.push(<span key="nc">{t("history:credits.not_charged")}</span>);
	if (free) status.push(<span key="free">{t("history:status.free")}</span>);
	if (isFailed && item.planned) {
		status.push(<span key="cost">{t("history:credits.would_cost", { credits: num(item.planned) })}</span>);
	}

	return (
		<li
			id={rowDomId(item.id)}
			tabIndex={-1}
			className="flex items-start gap-3 px-3 py-3 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/70"
			title={item.balance_after !== undefined ? t("history:credits.balance_after", { credits: num(item.balance_after) }) : undefined}
		>
			<span
				className={`mt-0.5 w-9 h-9 rounded-lg grid place-items-center shrink-0 ${
					isFailed ? "bg-status-fail/10 text-status-fail" : isRunning ? "bg-status-progress/10 text-status-progress" : "bg-accent-soft text-accent"
				}`}
				aria-hidden="true"
			>
				{isFailed ? <FiAlertCircle /> : isRunning ? <FiRefreshCw /> : <Icon />}
			</span>

			<div className="min-w-0 flex-1">
				<p className="text-sm font-semibold text-foreground break-words">
					{rowTitle(item, t)}
					{item.count && item.count > 1 ? (
						<span className="ml-1 font-normal text-muted">{t("history:credits.times", { n: num(item.count) })}</span>
					) : null}
				</p>
				{details.length > 0 && <p className="text-xs text-muted break-words">{details.join(" · ")}</p>}
				{item.text && <p className="text-xs text-muted break-words line-clamp-2">{t("history:quoted", { text: item.text })}</p>}
				{isFailed && (
					<p className="mt-1 text-xs text-status-fail">
						{t(`history:error.${item.error || "other"}`, { defaultValue: t("history:error.other") })}
					</p>
				)}
				{isRunning && item.planned ? (
					<p className="mt-1 text-xs text-status-progress">{t("history:credits.reserved", { credits: num(item.planned) })}</p>
				) : null}
				{item.note && <p className="mt-1 text-xs text-muted">{t(`history:note.${item.note}`, { defaultValue: "" })}</p>}
				{item.bonus ? <p className="mt-1 text-xs text-muted">{t("history:credits.bonus", { credits: num(item.bonus) })}</p> : null}
				{status.length > 0 && (
					<p className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[11px] text-muted sm:hidden">{status}</p>
				)}
			</div>

			<div className="text-right shrink-0 flex flex-col items-end gap-0.5">
				<span className={`text-sm font-bold tabular-nums whitespace-nowrap ${creditsClass}`}>
					{signed(item.credits, fmt.num)} {unit}
				</span>
				{money && (
					<span className="text-[11px] text-muted tabular-nums whitespace-nowrap" title={moneyNote}>
						{money}
					</span>
				)}
				{status.length > 0 && <span className="hidden sm:flex flex-col items-end gap-0.5 text-[11px] text-muted">{status}</span>}
				<time dateTime={item.at} className="text-[11px] text-muted tabular-nums">
					{fmt.time.format(new Date(item.at))}
				</time>
			</div>
		</li>
	);
}
