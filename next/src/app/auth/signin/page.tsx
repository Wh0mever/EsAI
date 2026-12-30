"use client";

import "@/assets/style.scss";
import { useCallback, useState, useEffect, useRef, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import Cookies from "js-cookie";
import { Alert } from "@/components/ui/alert/Alert";
import NextLink from "@/components/ui/nextLink/NextLink";
import EsaiLogo from "@/components/brand/EsaiLogo";
import { fetchData } from "@/tools/fetchData";
import SmartForm from "@/components/forms/SmartForm";
import SocialAuthButtons from "@/components/auth/SocialAuthButtons";
import PromoInviteBanner from "@/components/auth/PromoInviteBanner";
import { useGoogleLast } from "@/components/auth/useGoogleLast";
import { useBonusSettings } from "@/hooks/useBonusSettings";
import { trackRegistration } from "@/tools/analytics";
import { deviceKeyHeader } from "@/tools/deviceKey";
import { apiLang } from "@/lib/apiLang";
import {
	afterConfirm,
	afterRequest,
	cleanCode,
	cleanEmail,
	clock,
	forgetSentCode,
	loadSentCode,
	saveSentCode,
	secondsLeft,
	sentCodeAfter,
	type Verdict,
} from "@/lib/auth/otp";
import { rememberReturnPath, takeReturnPath } from "@/tools/authNext";
import { markWelcome } from "@/components/onboarding/welcomeFlag";

// Куда вести после входа, если «куда» не задано: всех — на главную. Новый пользователь
// там видит приветственное окно (Fara 06.12.2026: «после регистрации — на esai.kg, а не
// в ИИ-чат»); вернувшийся — тоже на главную, не в чат (Fara 09.12.2026: «после входа так
// же в чат идёт переход»).
const AFTER_SIGNUP = "/";
const AFTER_LOGIN = "/";

// На телефоне — 16 px: от меньшего шрифта iPhone приближает страницу под поле, и «Войти»
// уезжает за край. Ошибку видно и по рамке.
const FIELD_CLASS =
	"w-full rounded-xl bg-surface-2 border border-border text-foreground placeholder:text-muted-2 text-sm max-sm:text-base px-4 py-3 focus:border-accent focus:outline-none transition-colors aria-invalid:border-status-fail";
// Строчные кнопки под формой: 44 px под палец.
// !text-muted: цвет text-accent задан сильнее обычных классов (globals.css), и кнопка с
// отсчётом выглядела бы нажимаемой.
const LINK_CLASS =
	"min-h-11 cursor-pointer rounded-lg px-3 text-sm font-medium text-accent underline-offset-4 transition-colors hover:underline focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-default disabled:!text-muted disabled:no-underline";

function signin(response: any, setResponseData: any, t: any) {
	// Безопасный гард: не деструктурируем data вслепую — при ошибочном payload это крашит.
	const payload = response?.data?.data;
	if (!response?.ok || !payload || !payload.access || !payload.refresh) {
		setResponseData({
			status: "error",
			title: t("status.error"),
			message: t("status_extended.error"),
		});
		return;
	}
	const { access, refresh, user } = payload;

	Cookies.remove("access");
	Cookies.remove("refresh");
	Cookies.remove("user");
	Cookies.remove("sessionid");

	// Cookie-хардненинг: secure + sameSite lax (lax переживает возврат из OAuth); access короткоживущий.
	Cookies.set("access", access, { expires: 0.5, secure: true, sameSite: "lax" });
	Cookies.set("refresh", refresh, { expires: 15, secure: true, sameSite: "lax" });
	if (user !== undefined) {
		Cookies.set("user", JSON.stringify(user), { secure: true, sameSite: "lax" });
	}

	// Новый пользователь → показать приветственное окно + засчитать конверсию
	// «Регистрация» в Google Ads и цель «registration» в Яндекс.Метрике (ТОЛЬКО
	// для нового аккаунта, после подтверждения сервером — здесь уже есть JWT,
	// значит аккаунт действительно создан).
	try {
		if (payload.is_new) {
			markWelcome();
			try { (window as any).gtag_report_conversion?.(); } catch {}
			// Уход отсюда происходит через 1.5 с (см. useEffect по responseData),
			// так что ждать отправки не нужно — успевает.
			trackRegistration();
		}
	} catch {}

	setResponseData({
		status: "success",
		title: t("status.success"),
		message: t("status_extended.success"),
		isNew: Boolean(payload.is_new),
	});
}

export default function SignIn() {
	const { t, i18n } = useTranslation("common");
	// Размер приветственного бонуса берём из админки, а не хардкодим в тексте.
	const bonus = useBonusSettings();
	// Внутри Instagram: код на почту, под ним Telegram и последним Google.
	const googleLast = useGoogleLast();
	// 2-шаговый email-OTP без пароля: request (ввод email) -> verify (ввод кода)
	const [step, setStep] = useState<"request" | "verify">("request");
	const [email, setEmail] = useState("");
	const [code, setCode] = useState("");
	// Что сказать под полем. Слова стоят, пока человек не сделает следующий шаг:
	// окошко сверху пропадало раньше, чем его успевали прочесть.
	const [note, setNote] = useState<Verdict | null>(null);
	// Когда можно просить письмо снова. Считаем от часов, а не от числа тиков: пока
	// человек читает почту, браузер почти не будит эту вкладку.
	const [retryAt, setRetryAt] = useState(0);
	const [now, setNow] = useState(0);
	const [busy, setBusy] = useState<"" | "form" | "resend">("");
	const emailRef = useRef<HTMLInputElement | null>(null);
	const codeRef = useRef<HTMLInputElement | null>(null);
	const resendRef = useRef<HTMLButtonElement | null>(null);
	// Необязательный промокод: сохраняем в cookie esai_promo (30 дней) до отправки
	// формы — бэк активирует его при создании аккаунта. Не влияет на сам вход.
	const [promo, setPromo] = useState("");
	const [responseData, setResponseData] = useState<any>(null);
	const [showAlert, setShowAlert] = useState(false);
	// Одна и та же функция: с новой окошко начинало свои 9 секунд заново при каждом тике отсчёта.
	const closeAlert = useCallback(() => setShowAlert(false), []);
	const [alertTitle, setAlertTitle] = useState(t("status.success"));
	const [alertMessage, setAlertMessage] = useState("");
	const [alertType, setAlertType] = useState<"success" | "error" | "info" | "warning">("info");
	// Вход через Google или Telegram не удался — сервер вернул сюда с ?error=. Раньше страница
	// молчала, и человек не понимал, почему снова на входе.
	const [socialFailed, setSocialFailed] = useState<"failed" | "blocked" | null>(null);

	/** Курсор — в поле или на кнопку. С паузой: на время запроса форма выключена, и фокус бы не встал. */
	const focusOn = (ref: RefObject<HTMLInputElement | HTMLButtonElement | null>, select = false) => {
		window.setTimeout(() => {
			ref.current?.focus();
			if (select && ref.current instanceof HTMLInputElement) ref.current.select();
		}, 60);
	};

	// Реф-код из ?ref → cookie esai_ref (на случай прямой ссылки /auth/signin?ref=).
	// Основной путь ставит cookie на /auth/signup, но дублируем для надёжности.
	useEffect(() => {
		try {
			const params = new URLSearchParams(window.location.search);
			const ref = params.get("ref");
			if (ref) Cookies.set("esai_ref", ref, { expires: 30, sameSite: "lax" });
			// Куда вернуть после входа. Запоминаем сразу: кнопки Google и
			// Telegram уводят со страницы, и параметр из адреса до колбэка не доедет.
			const next = params.get("next");
			if (next) rememberReturnPath(next);
			const error = params.get("error");
			if (error === "social_login_failed" || error === "link_failed") setSocialFailed("failed");
			if (error === "blocked") setSocialFailed("blocked");
			if (error) {
				// Сказали один раз. В адресе отказ остался бы насовсем: обновил страницу или
				// вернулся «назад» — и снова «не получилось», хотя человек ничего не нажимал.
				params.delete("error");
				const rest = params.toString();
				window.history.replaceState(
					window.history.state,
					"",
					window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash,
				);
			}
			// Код уже просили, а страницу обновили или закрыли, пока искали письмо: сразу
			// показываем поле для кода. Раньше оно пропадало, и вписать код было некуда.
			const sent = loadSentCode();
			if (sent) {
				setEmail(sent.email);
				setRetryAt(sent.retryAt);
				setNow(Date.now());
				setStep("verify");
				focusOn(codeRef);
			}
			// Промокод: из ?promo или ранее сохранённой cookie → префилл поля.
			const promoParam = params.get("promo");
			const saved = Cookies.get("esai_promo");
			const initial = (promoParam || saved || "").trim();
			if (initial) {
				setPromo(initial);
				Cookies.set("esai_promo", initial, { expires: 30, sameSite: "lax" });
			}
		} catch {}
	}, []);

	// Пишем промокод в cookie на каждый ввод, чтобы он точно ушёл на бэк при
	// регистрации (в т.ч. через соц-вход, который уходит с текущего origin).
	const onPromoChange = (value: string) => {
		setPromo(value);
		try {
			const v = value.trim();
			if (v) Cookies.set("esai_promo", v, { expires: 30, sameSite: "lax" });
			else Cookies.remove("esai_promo");
		} catch {}
	};

	useEffect(() => {
		// Ошибку соцвхода (?error=) показываем тем же окошком, пока человек сам ничего не отправил;
		// текст берём здесь, а не при чтении адреса, — чтобы он был на языке, который успел загрузиться.
		const data =
			responseData ??
			(socialFailed
				? {
						status: "error",
						title: t("status.error"),
						message:
							socialFailed === "blocked"
								? t("auth.blocked")
								: t("auth.social_failed", {
										defaultValue:
											"Не получилось войти через Google или Telegram. Попробуйте ещё раз или войдите кодом на почту.",
									}),
					}
				: null);
		if (data) {
			setShowAlert(true);
			setAlertTitle(data.title || t("status.success"));
			setAlertMessage(data.message || t("status_extended.success"));
			setAlertType(data.status || "warning");
			if (data.status === "success") {
				setTimeout(() => {
					// Раньше здесь всегда был чат — и гость, пришедший из студии
					// или тарифов «с возвратом», терял то, ради чего входил.
					window.location.href = takeReturnPath(
						data.isNew ? AFTER_SIGNUP : AFTER_LOGIN,
						new URLSearchParams(window.location.search).get("next"),
					);
				}, 1500);
			}
		}
	}, [responseData, socialFailed, t]);

	const left = step === "verify" ? secondsLeft(retryAt, now) : 0;
	const waiting = left > 0;
	useEffect(() => {
		if (!waiting) return;
		const timer = window.setInterval(() => setNow(Date.now()), 1000);
		return () => window.clearInterval(timer);
	}, [waiting]);

	// Вошли: страница вот-вот уйдёт, и второе нажатие спросило бы уже использованный код.
	const done = responseData?.status === "success";

	/** Попросить письмо с кодом: первый раз или «Отправить ещё раз». */
	const requestCode = async (address: string) => {
		// X-Device-Key — постоянный UUID устройства. Нужен для блокировок: по нему видно,
		// что «новый» пользователь заходит с устройства, где уже заводили аккаунт.
		const response = await fetchData(
			"users/signin/",
			"POST",
			{ email: address, lang: apiLang(i18n.language) },
			false,
			deviceKeyHeader(),
		);
		if (response.data?.status === "authenticated") {
			// На случай, если бэк сразу авторизует (например доверенная сессия)
			signin(response, setResponseData, t);
			return;
		}
		const verdict = afterRequest(response, step);
		const at = Date.now();
		const retry = verdict.retryAfter === undefined ? retryAt : at + verdict.retryAfter * 1000;
		setNow(at);
		setRetryAt(retry);
		setEmail(address);
		setNote(verdict.key ? verdict : null);
		if (verdict.step === "verify") {
			saveSentCode(sentCodeAfter(address, verdict, loadSentCode(at), at, retry));
			if (verdict.sent) setCode("");
			setStep("verify");
			focusOn(codeRef);
		} else {
			forgetSentCode();
			setStep("request");
			// Дело не в адресе (почта отказала, нет связи) — поле не трогаем: клавиатура
			// телефона закрыла бы и слова, и кнопки Google и Telegram.
			if (verdict.invalid) focusOn(emailRef, true);
		}
	};

	/** Проверить код: POST users/signin/confirm/ { email, code } */
	const confirmCode = async (digits: string) => {
		const response = await fetchData("users/signin/confirm/", "POST", { email, code: digits }, false, deviceKeyHeader());
		if (response.data?.status === "authenticated") {
			forgetSentCode();
			setNote(null);
			signin(response, setResponseData, t);
			return;
		}
		const verdict = afterConfirm(response);
		setNote(verdict);
		if (verdict.dead) {
			// Этот код уже не сработает — следующий шаг один: новое письмо. Ждать его, бывает,
			// меньше, чем шёл отсчёт: после последней попытки пауза короче.
			const at = Date.now();
			const retry = verdict.retryAfter === undefined ? retryAt : at + verdict.retryAfter * 1000;
			const known = loadSentCode(at);
			if (known) saveSentCode({ ...known, retryAt: retry });
			setCode("");
			setNow(at);
			setRetryAt(retry);
			focusOn(resendRef);
		} else if (verdict.invalid) {
			focusOn(codeRef, true);
		}
	};

	const onSubmit = async (data: any) => {
		if (busy || done) return;
		setBusy("form");
		try {
			if (step === "request") {
				// Значение — из самой формы: подсказка браузера могла вписать его мимо нас.
				const address = cleanEmail(data.email);
				if (!address) {
					// Пустое поле и опечатку видно сразу. Раньше их отвечал сервер — окошком
					// вверху, которое на телефоне закрывала клавиатура.
					const key = String(data.email || "").trim() ? "auth.email_bad" : "auth.email_empty";
					setNote({ step: "request", key, tone: "error", invalid: true });
					focusOn(emailRef);
					return;
				}
				await requestCode(address);
			} else {
				const digits = cleanCode(data.code);
				if (!digits) {
					setNote({ step: "verify", key: "auth.code_empty", tone: "error", invalid: true });
					focusOn(codeRef);
					return;
				}
				await confirmCode(digits);
			}
		} finally {
			setBusy("");
		}
	};

	const resend = async () => {
		if (busy || waiting || done) return;
		setBusy("resend");
		try {
			await requestCode(email);
		} finally {
			setBusy("");
		}
	};

	/** «Изменить почту»: обратно к адресу, прежний — в поле, поправить одну букву. */
	const changeEmail = () => {
		forgetSentCode();
		setCode("");
		setNote(null);
		setStep("request");
		focusOn(emailRef, true);
	};

	// Начали исправлять — прежняя ошибка уже не про то, что в поле.
	const clearError = () => setNote((n) => (n?.tone === "error" ? null : n));

	const noteLine = note?.key && (
		<p
			id="signin-note"
			role={note.tone === "error" ? "alert" : "status"}
			className={`text-sm leading-snug ${note.tone === "error" ? "text-status-fail" : "text-muted"}`}
		>
			{t(note.key, note.values)}
		</p>
	);

	const orLine = (
		<div className="relative flex items-center justify-center">
			<span className="w-full border-t border-border" />
			<span className="absolute px-3 text-xs uppercase tracking-wide text-muted-2 bg-background">
				{t("auth.or", { defaultValue: "или" })}
			</span>
		</div>
	);

	return (
		<div className="w-full flex flex-col gap-7">
			<Alert
				show={showAlert}
				title={alertTitle}
				message={alertMessage}
				type={alertType}
				onClose={closeAlert}
				position="top"
				offset={20}
				autoClose
				// Ошибку надо успеть прочесть: в ней сказано, как войти иначе. Две секунды — только на «код отправлен».
				autoCloseDuration={alertType === "error" ? 9000 : 2000}
				closeButton
			/>

			{/* Лого только на мобиле (на десктопе оно в левой панели) */}
			<NextLink href="/" className="lg:hidden flex justify-center">
				<EsaiLogo className="h-8 w-auto" />
			</NextLink>

			<div className="text-center space-y-1">
				<h1 className="text-2xl font-bold text-foreground">{t("auth.login", { defaultValue: "Войти" })}</h1>
			</div>

			{/* Пришли по ссылке с промокодом — что он даёт (скидка или кредиты). */}
			<PromoInviteBanner />

			{/* CTA клиента — заметный блок с золотым акцентом на «3 000 кредитов» */}
			<div className="rounded-2xl border border-accent/40 bg-accent/[0.07] px-5 py-4 text-center">
				{/* Про бонус за регистрацию больше не обещаем: клиент его убрал,
				    кредиты теперь начисляются каждый день. Числа в тексте нет
				    намеренно — размер меняется в админке. */}
				<p className="text-base sm:text-lg font-semibold text-foreground leading-snug">
					{t("auth.cta_part1", {
						defaultValue: "🎁 Войдите в 1 клик и получайте бесплатные кредиты каждый день.",
					})}
				</p>
				<p className="text-sm text-muted mt-1">
					{t("auth.cta_part2", { defaultValue: "Без карты. Без подписки." })}
				</p>
			</div>

			{!googleLast && (
				<>
					<SocialAuthButtons />
					{orLine}
				</>
			)}

			<SmartForm
				onSubmit={onSubmit}
				submitLabel={step === "request" ? t("auth.get_code", { defaultValue: "Получить код" }) : t("auth.login", { defaultValue: "Войти" })}
				loadingLabel={t("status.loading")}
				className="w-full flex flex-col gap-4"
				disabled={done || busy === "resend"}
				// Об ошибке говорим сами, под полем и на языке сайта, а не подсказкой браузера.
				noValidate
			>
				{step === "request" && (
					<>
						<div className="w-full flex flex-col gap-1.5">
							<label htmlFor="email" className="text-sm text-muted">
								{t("auth.email")} <span className="text-accent">*</span>
							</label>
							<input
								ref={emailRef}
								id="email"
								name="email"
								type="email"
								className={FIELD_CLASS}
								defaultValue={email}
								onChange={clearError}
								placeholder={t("auth.enter_email")}
								autoComplete="email"
								autoCapitalize="none"
								spellCheck={false}
								aria-invalid={note?.invalid || undefined}
								aria-describedby={noteLine ? "signin-note" : undefined}
							/>
							{noteLine}
						</div>
						{/* Необязательный промокод. Значение хранится вне SmartForm (в cookie),
						    поэтому name не задаём — чтобы не попасть в payload входа. */}
						<div className="w-full flex flex-col gap-1.5">
							<label htmlFor="promo" className="text-sm text-muted">
								{t("auth.promo_label", { defaultValue: "Промокод (необязательно)" })}
							</label>
							<input
								id="promo"
								type="text"
								className={`${FIELD_CLASS} uppercase`}
								value={promo}
								onChange={(e) => onPromoChange(e.target.value)}
								placeholder={t("auth.promo_ph", { defaultValue: "Введите промокод" })}
								autoComplete="off"
							/>
						</div>
					</>
				)}
				{step === "verify" && (
					<div className="w-full flex flex-col gap-1.5">
						<label htmlFor="code" className="text-sm text-muted">
							{t("auth.enter_code")} <span className="text-accent">*</span>
						</label>
						<p id="code-sent-to" className="text-xs text-muted [overflow-wrap:anywhere]">
							{t("auth.code_sent_to", { defaultValue: "Код отправлен на email" })} {email}
						</p>
						{/* Цифровая клавиатура и подсказка кода из письма — у телефона. Длину не
						    ограничиваем: у тестового входа платёжной системы код длиннее. */}
						<input
							ref={codeRef}
							id="code"
							name="code"
							type="text"
							className={`${FIELD_CLASS} text-center tracking-[0.4em] placeholder:tracking-normal`}
							value={code}
							onChange={(e) => {
								setCode(cleanCode(e.target.value));
								clearError();
							}}
							placeholder={t("auth.code_ph")}
							inputMode="numeric"
							autoComplete="one-time-code"
							enterKeyHint="go"
							aria-invalid={note?.invalid || undefined}
							aria-describedby={noteLine ? "signin-note code-sent-to code-hint" : "code-sent-to code-hint"}
						/>
						{noteLine}
						<p id="code-hint" className="text-xs text-muted">
							{t("auth.code_hint")}
						</p>
					</div>
				)}
			</SmartForm>

			{step === "verify" && !done && (
				<div className="-mt-4 flex flex-col items-center sm:flex-row sm:justify-center">
					<button
						ref={resendRef}
						type="button"
						onClick={() => void resend()}
						disabled={waiting || busy !== ""}
						className={`${LINK_CLASS} tabular-nums`}
					>
						{busy === "resend"
							? t("auth.resending")
							: waiting
								? t("auth.resend_in", { time: clock(left) })
								: t("auth.resend")}
					</button>
					<button type="button" onClick={changeEmail} disabled={busy !== ""} className={LINK_CLASS}>
						{t("auth.change_email")}
					</button>
				</div>
			)}

			{googleLast && (
				<>
					{orLine}
					<SocialAuthButtons googleLast />
				</>
			)}

			{/* Подпись: аккаунт создаётся автоматически при первом входе. Без ссылок на регистрацию/сброс пароля. */}
			<p className="text-center text-xs text-muted-2">
				{t("auth.auto_create_hint", { defaultValue: "Впервые? Аккаунт создастся автоматически." })}
			</p>
		</div>
	);
}
