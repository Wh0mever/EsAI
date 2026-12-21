"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { CHAT_PATH } from "@/lib/nav/paths";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { FiMenu, FiPlus, FiZap, FiFilm, FiX } from "react-icons/fi";
import { ensureAccess, fetchData, getToken } from "@/tools/fetchData";
import { streamChat } from "@/tools/streamChat";
import { getGuestId } from "@/lib/guest";
import { isJwtValid } from "@/tools/jwt";
import type { Message, ChatSource } from "@/types/chat";
import type { AiModel } from "./ModelSelector";
import ChatMessages from "./ChatMessages";
import ChatComposer from "./ChatComposer";
import StartScreen from "./StartScreen";
import PushPromptBanner from "./PushPromptBanner";
import type { VideoSettings } from "./VideoParamsPanel";
import ChatSidebar, { type ChatItem } from "./ChatSidebar";
import EsaiLogo from "@/components/brand/EsaiLogo";
import TopUpModal from "./TopUpModal";
import { useTopUpRequest } from "@/lib/topupRequest";
import GuestLimitModal from "./GuestLimitModal";
import { useBonusSettings } from "@/hooks/useBonusSettings";
import PaywallModal, { type PaywallContext, type PaywallReason } from "./PaywallModal";
import { useBalance } from "@/hooks/useBalance";
import { useCreditMoney } from "@/hooks/useCreditMoney";
import CurrencyToggle from "@/components/money/CurrencyToggle";
import { findNewVideo, planRetry, type LiveMessage } from "./chatRetry";

type Props = {
  /** existing session id when opened from /dashboard/text-chat/<id> */
  chatId?: string;
  /** chat mode kept for routing parity with the dashboard */
  mode?: string;
  /**
   * Контент, который рисуется СРАЗУ ПОД шапкой чата (меню/лого/баланс) и НАД
   * стартовым экраном — используется главной страницей для HomeHero (клиент
   * попросил шапку чата первым элементом на экране, Hero сразу под ней, см.
   * app/(home)/page.tsx). Показывается только на стартовом экране: как
   * только пользователь начинает переписку, чат занимает всю высоту вьюпорта
   * (см. style ниже) — держать там ещё и Hero было бы тесно/лишне.
   */
  heroSlot?: ReactNode;
  /**
   * Контент между композером и баннером «Создание мультфильмов» на стартовом
   * экране — главная страница передаёт сюда WhyEsAI (клиент попросил: сразу
   * после чата «Почему EsAI», потом уже мультфильмы, см. StartScreen.tsx и
   * app/(home)/page.tsx).
   */
  belowComposerSlot?: ReactNode;
  /**
   * Чипы готовых промптов на стартовом экране (см. StartScreen.tsx) — ТОЛЬКО
   * на /dashboard/text-chat (клиент явно попросил их НЕ показывать на
   * главной, см. ClientDashboard.tsx).
   */
  showQuickPrompts?: boolean;
  /**
   * Контент ПОД чатом (маркетинговые секции главной, футер). Показывается
   * только пока диалог не начат: после первого сообщения чат разворачивается
   * на весь экран, и всё остальное должно исчезнуть, чтобы страница не
   * прокручивалась вниз (просьба клиента — «после первого промта только чат»).
   */
  belowChatSlot?: ReactNode;
};

const MODE = "text-chat";

/** error_code values that map to the branded up-sell (PaywallModal). */
const PAYWALL_CODES: PaywallReason[] = [
  "premium_locked",
  "insufficient_balance",
  "insufficient_tokens",
  "daily_limit_reached",
];

// Ожидание ролика после обрыва связи (см. watchForVideo): раз в 20 с, до 10 мин.
const VIDEO_WATCH_INTERVAL_MS = 20_000;
const VIDEO_WATCH_MAX_MS = 10 * 60_000;

/**
 * ChatWorkspace — the full EsAI chat experience used by both `/` and the
 * dashboard. First screen is the chat itself (start screen → conversation).
 */
export default function ChatWorkspace({ chatId, mode = MODE, heroSlot, belowComposerSlot, showQuickPrompts, belowChatSlot }: Props) {
  const router = useRouter();
  const { t, i18n } = useTranslation("common");

  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [attachments, setAttachments] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [model, setModel] = useState("");
  // Активная сессия: из пропа (URL /dashboard/text-chat/<id>) ИЛИ созданная
  // первым сообщением на стартовом /chat. КРИТично: после создания сессии держим
  // её id здесь и шлём в chat_id, иначе каждое сообщение = новая сессия и чат
  // «не помнит» предыдущее (и файлы из истории не учитываются).
  const [sessionId, setSessionId] = useState<string | undefined>(chatId);
  useEffect(() => { setSessionId(chatId); }, [chatId]);
  // Поддерживает ли выбранная модель изображения (vision). undefined — ещё не
  // известно (не блокируем). Нужно, чтобы не отправлять картинку в текстовую
  // модель (иначе провайдер вернёт ошибку «no image input»).
  const [modelVision, setModelVision] = useState<boolean | undefined>(undefined);
  // Видео-модель (category === "video"): к ней можно прикрепить ФОТО как первый
  // кадр (image-to-video), несмотря на supports_vision=false — не блокируем.
  // Размер приветственного бонуса для подписи под кнопкой «Войти».
  const bonus = useBonusSettings();
  const [modelIsVideo, setModelIsVideo] = useState(false);
  // Модель генерации изображений (category==="image", напр. FLUX/Nano Banana): к
  // ней МОЖНО прикрепить фото — для FLUX это редактирование (замена фона/объектов),
  // несмотря на supports_vision=false. Не блокируем прикрепление.
  const [modelIsImageEdit, setModelIsImageEdit] = useState(false);
  // Длительность ролика для видео-моделей (секунды). null — ещё не выбрана,
  // тогда бэкенд возьмёт дефолт из настроек. Сбрасывается при смене модели:
  // у разных моделей разные допустимые значения (Veo — 4/6/8, Seedance — 4…30).
  const [videoSettings, setVideoSettings] = useState<VideoSettings>({
    duration: null,
    resolution: null,
    aspectRatio: null,
    firstFrame: null,
    lastFrame: null,
  });
  const patchVideoSettings = useCallback(
    (patch: Partial<VideoSettings>) => setVideoSettings((prev) => ({ ...prev, ...patch })),
    []
  );
  // Ссылка на ролик, который продлеваем. Пока не пусто — следующее сообщение
  // уйдёт как продолжение: новый сегмент начнётся с последнего кадра этого
  // видео, и оба склеятся в один файл (см. core/ai/video_edit.py).
  const [extendVideoUrl, setExtendVideoUrl] = useState<string | null>(null);
  // Высота вьюпорта с учётом клавиатуры (мобайл): держим контейнер равным
  // visualViewport.height, чтобы при открытии клавиатуры layout СЖИМАЛСЯ и поле
  // ввода/контент оставались в видимой зоне, а не уезжали под клавиатуру.
  const [viewportH, setViewportH] = useState<string>("100dvh");
  // Открыта ли экранная клавиатура (мобайл): вьюпорт заметно ниже окна. Нужно,
  // чтобы на стартовом экране прижать контент к верху (без пустого провала под
  // композером), а в обычном состоянии — центрировать.
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  useEffect(() => {
    const vv = typeof window !== "undefined" ? window.visualViewport : null;
    if (!vv) return;
    const apply = () => {
      setViewportH(`${Math.round(vv.height)}px`);
      setKeyboardOpen(vv.height < window.innerHeight * 0.8);
    };
    apply();
    vv.addEventListener("resize", apply);
    vv.addEventListener("scroll", apply);
    return () => {
      vv.removeEventListener("resize", apply);
      vv.removeEventListener("scroll", apply);
    };
  }, []);
  const [animateIndex, setAnimateIndex] = useState<number | null>(null);
  const [webSearch, setWebSearch] = useState(false);
  // Растёт при программной подстановке промпта (быстрые действия, каталог
  // задач) — сигнал для ChatComposer поставить фокус и курсор в конец текста.
  const [focusSignal, setFocusSignal] = useState(0);

  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [topUpOpen, setTopUpOpen] = useState(false);
  // Напоминание об остатке открывает пакеты прямо здесь, без ухода из чата.
  useTopUpRequest(() => setTopUpOpen(true));
  /** non-null shows the branded up-sell modal (premium/insufficient/daily). */
  const [paywall, setPaywall] = useState<PaywallContext | null>(null);
  const [guestLimitOpen, setGuestLimitOpen] = useState(false);
  /** Remaining free guest messages, shown until the user signs in. null = unknown. */
  const [guestFree, setGuestFree] = useState<{ used: number; limit: number } | null>(null);
  const [chats, setChats] = useState<ChatItem[]>([]);

  const { balance, setBalance, refresh: refreshBalance } = useBalance();
  // «≈ 449 сом» — оплаченная часть баланса (ТЗ Fara 03.12.2026); null — показывать нечего.
  const paidMoney = useCreditMoney().paid();

  // --- Активный запрос ---
  // Один запрос за раз: Enter во время стрима раньше отправлял второе
  // сообщение, и два стрима писали в один «живой» пузырь.
  const sendingRef = useRef(false);
  // Поколение стрима: «Новый чат», смена чата, удаление открытого чата и
  // размонтирование его увеличивают — события старого стрима после этого
  // игнорируются (раньше недописанный ответ дописывался в новый чат).
  const genRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  // «Эпоха» чата для фонового ожидания видео (watchForVideo): меняется только
  // при уходе из текущего чата, а не на каждом новом сообщении.
  const chatEpochRef = useRef(0);
  const videoPollsRef = useRef<Set<number>>(new Set());
  // Зеркала состояния для асинхронного ожидания видео (замыкание устаревает).
  const sessionIdRef = useRef<string | undefined>(chatId);
  useEffect(() => { sessionIdRef.current = sessionId; }, [sessionId]);
  const chatsRef = useRef<ChatItem[]>([]);
  useEffect(() => { chatsRef.current = chats; }, [chats]);
  const messagesRef = useRef<Message[]>([]);
  useEffect(() => { messagesRef.current = messages; }, [messages]);
  const inputRef = useRef("");
  useEffect(() => { inputRef.current = input; }, [input]);
  // Длина переписки в момент «Продолжить» (null — последним был обычный
  // вопрос): «Повторить» после продолжения повторяет «Продолжи.», а не весь
  // исходный вопрос (см. planRetry).
  const continueFromRef = useRef<number | null>(null);

  /** Оборвать текущий стрим (fetch abort) и пометить его события устаревшими. */
  const abortActive = useCallback(() => {
    genRef.current += 1;
    try { abortRef.current?.abort(); } catch {}
    abortRef.current = null;
    sendingRef.current = false;
    setLoading(false);
  }, []);

  /** Прекратить ожидание роликов прошлого чата. */
  const stopVideoWatch = useCallback(() => {
    chatEpochRef.current += 1;
    videoPollsRef.current.forEach((id) => window.clearTimeout(id));
    videoPollsRef.current.clear();
  }, []);

  useEffect(() => () => {
    abortActive();
    stopVideoWatch();
  }, [abortActive, stopVideoWatch]);

  // Авторизован ли пользователь. Гостю вместо баланса «0» показываем кнопку
  // «Войти» (в шапке и в меню) — вход сразу на виду, ноль не пугает. Считаем
  // после монтирования (cookie доступен только на клиенте). ensureAccess:
  // access живёт 12 ч — с истёкшим access, но живым refresh тихо обновляем
  // токен, иначе назавтра платящий человек видел гостевой режим. Повторяем при
  // возврате во вкладку/PWA из фона (приложение могло простоять сутки).
  const [isAuthed, setIsAuthed] = useState(false);
  useEffect(() => {
    let on = true;
    const check = () => {
      ensureAccess().then((ok) => {
        if (on) setIsAuthed(ok);
      });
    };
    check();
    const onVisible = () => {
      if (document.visibilityState === "visible") check();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      on = false;
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  const started = messages.length > 0;

  /**
   * Routes a refusal (from the SSE error frame OR the JSON fallback) to the
   * right modal. `data` carries `error_code` and any extra fields the backend
   * attached (min_package_kgs, balance_tokens, required_estimate, limit).
   * Returns true when it consumed the error so the caller can skip the generic
   * error bubble. `guest` lets us still honour the legacy guest-limit shape.
   */
  const handleErrorCode = useCallback(
    (data: any, opts?: { authed?: boolean }): boolean => {
      const code: string | undefined =
        data?.error_code || (typeof data?.error === "string" ? data.error : undefined);

      // Guest exhausted free quota -> sign-in modal (ТЗ 3.1).
      if (code === "guest_limit_reached" || (opts?.authed === false && code === "unauthorized")) {
        setGuestLimitOpen(true);
        return true;
      }

      if (code && (PAYWALL_CODES as string[]).includes(code)) {
        setPaywall({
          reason: code as PaywallReason,
          minPackageKgs:
            typeof data?.min_package_kgs === "number" ? data.min_package_kgs : undefined,
          balanceTokens:
            typeof data?.balance_tokens === "number" ? data.balance_tokens : undefined,
          requiredEstimate:
            typeof data?.required_estimate === "number" ? data.required_estimate : undefined,
          limit: typeof data?.limit === "number" ? data.limit : undefined,
        });
        return true;
      }
      return false;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  /* ---------- deep-link from SEO pages: /chat?model=<openrouter_id>&q=<prompt> ---------- */
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const sp = new URLSearchParams(window.location.search);
      const qModel = sp.get("model");
      const qPrompt = sp.get("q");
      let changed = false;
      if (qModel) {
        setModel(qModel);
        // ModelSelector initialises its selection from this key, so keep it in sync.
        try { localStorage.setItem("esai-model", qModel); } catch {}
        changed = true;
      }
      if (qPrompt) {
        setInput(qPrompt);
        changed = true;
      }
      // Clean the URL so a refresh/share doesn't re-trigger the prefill.
      if (changed) {
        const clean = window.location.pathname + window.location.hash;
        window.history.replaceState({}, "", clean);
      }
    } catch {}
    // run once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ---------- load sessions list (только для авторизованных) ---------- */
  useEffect(() => {
    let mounted = true;
    (async () => {
      // У гостя истории/сессий нет — НЕ дёргаем авторизованный эндпоинт, иначе
      // в консоли сыплется 401 (Unauthorized) на /api/ai/sessions/. Истёкший
      // access при живом refresh сначала тихо обновляем.
      if (!(await ensureAccess())) {
        if (mounted) setChats([]);
        return;
      }
      try {
        const res = await fetchData<ChatItem[]>("ai/sessions/", "GET", null, true);
        if (mounted) setChats(Array.isArray(res?.data) ? res.data : []);
      } catch {
        if (mounted) setChats([]);
      }
    })();
    return () => { mounted = false; };
  }, []);

  // keep sidebar in sync when a session is created elsewhere
  useEffect(() => {
    const onCreated = (e: any) => {
      const d = e?.detail;
      if (!d?.id) return;
      setChats((prev) => {
        const exists = prev.some((c) => String(c.uid || c.id) === String(d.uid || d.id));
        if (exists) return prev;
        return [{ id: d.id, uid: d.uid || d.id, title: d.title || "New Chat", chat_mode: d.chat_mode || mode }, ...prev];
      });
    };
    window.addEventListener("chat:session-created", onCreated as any);
    return () => window.removeEventListener("chat:session-created", onCreated as any);
  }, [mode]);

  // Идёт ли загрузка истории существующего чата. Пока true — показываем спиннер,
  // а НЕ стартовый экран: иначе при открытии/переключении чата на медленном
  // интернете мелькала «главная», пока подгружалась история (жалоба клиента).
  const [hydrating, setHydrating] = useState<boolean>(!!chatId);

  /* ---------- hydrate history for an existing session ---------- */
  useEffect(() => {
    let ignore = false;
    // Переключили/закрыли чат: обрываем стрим и ожидание видео прошлого чата,
    // иначе их события патчили сообщения уже другого чата.
    abortActive();
    stopVideoWatch();
    continueFromRef.current = null;
    if (!chatId) {
      setMessages([]);
      setHydrating(false);
      return;
    }
    // Сразу показываем загрузку нового чата (без стартового экрана и без старой
    // истории от предыдущего чата).
    setHydrating(true);
    setMessages([]);
    (async () => {
      try {
        const res = await fetchData<any>(`ai/sessions/${chatId}/`, "GET", null, true);
        if (ignore) return;
        // Чат удалён (в другой вкладке/устройстве) — не держим мёртвую сессию:
        // иначе следующее сообщение уходило бы в несуществующий чат.
        if (res?.status === 404) {
          router.replace(CHAT_PATH);
          return;
        }
        const history = (res?.data?.messages || res?.data?.results?.messages) as Message[] | undefined;
        if (Array.isArray(history)) setMessages(history);
      } catch {
        if (!ignore) setMessages([]);
      } finally {
        if (!ignore) setHydrating(false);
      }
    })();
    return () => { ignore = true; };
    // router намеренно не в зависимостях: перезапуск этого эффекта обрывает
    // стрим и очищает переписку — только на смене chatId.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, abortActive, stopVideoWatch]);

  /* ---------- guest chat: persist transcript + migrate into account on login ---------- */
  // Гостевой чат в БД не пишется. Держим транскрипт в localStorage и после
  // логина импортируем его в аккаунт (эндпоинт ai/sessions/import/).
  useEffect(() => {
    try {
      if (isAuthed || isJwtValid(getToken("access"))) return; // только гость
      const real = messages.filter(
        (m) =>
          (m.role === "user" || m.role === "assistant") &&
          (m.content || "").trim() &&
          (m as any).variant !== "error" &&
          !(m as any).streaming
      );
      if (real.length >= 2) {
        localStorage.setItem(
          "esai-guest-pending",
          JSON.stringify(real.slice(-60).map((m) => ({ role: m.role, content: m.content, attachments: (m as any).attachments || null })))
        );
      }
    } catch {}
  }, [messages, isAuthed]);

  useEffect(() => {
    if (chatId) return; // открыт конкретный чат — не трогаем
    let pending: any[] = [];
    try { pending = JSON.parse(localStorage.getItem("esai-guest-pending") || "[]"); } catch {}
    if (!Array.isArray(pending) || pending.length < 2) return;
    let on = true;
    (async () => {
      if (!(await ensureAccess()) || !on) return;
      const res = await fetchData<any>("ai/sessions/import/", "POST", { messages: pending }, true);
      const s = (res?.data as any)?.session;
      if (!on) return;
      if (res.ok && s?.uid) {
        try { localStorage.removeItem("esai-guest-pending"); } catch {}
        continueFromRef.current = null;
        setMessages(pending.map((m: any) => ({ role: m.role, content: m.content, attachments: m.attachments || undefined })) as Message[]);
        setSessionId(s.uid);
        try { window.dispatchEvent(new CustomEvent("chat:session-created", { detail: { id: s.uid, uid: s.uid, title: s.title, chat_mode: mode } })); } catch {}
      }
    })();
    return () => { on = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ---------- видео после обрыва связи ---------- */
  // Ролик снимается минуты. Если связь оборвалась (телефон уснул, сменилась
  // сеть), сервер всё равно доснимает и спишет кредиты, а фронт писал
  // «Сетевая ошибка» и убирал плейсхолдер — человек платил за невидимое
  // видео. Теперь: «Видео ещё снимается…» и раз в 20 с (до 10 мин) смотрим
  // историю чата, пока ролик не появится.
  const watchForVideo = useCallback(
    (w: { cid: string; sid?: string; content: string; knownSessions: string[]; knownMsgIds: string[] }) => {
      const epoch = chatEpochRef.current;
      const startedAt = Date.now();

      async function tick() {
        if (chatEpochRef.current !== epoch) return;
        try {
          // Новый чат: id сессии приходит только в done — ищем среди сессий,
          // появившихся после отправки.
          let candidates: string[] = w.sid ? [w.sid] : [];
          if (!w.sid) {
            const list = await fetchData<ChatItem[]>("ai/sessions/", "GET", null, true);
            candidates = (Array.isArray(list?.data) ? list.data : [])
              .map((c) => String(c.uid || c.id))
              .filter((id) => !w.knownSessions.includes(id))
              .slice(0, 3);
          }
          for (const cand of candidates) {
            if (chatEpochRef.current !== epoch) return;
            const res = await fetchData<{ messages?: Message[] }>(`ai/sessions/${cand}/`, "GET", null, true);
            if (chatEpochRef.current !== epoch) return;
            // Уже показанное берём на КАЖДОМ опросе: пока ждали, в чате могли
            // появиться ответы на следующие вопросы — они не наш ролик.
            const onScreen = messagesRef.current.filter((m) => m.id != null).map((m) => String(m.id));
            const video = findNewVideo(res?.data?.messages, w.content, [...w.knownMsgIds, ...onScreen]);
            if (!video) continue;
            setMessages((prev) => {
              // Страховка: этот ролик уже на экране — не дублируем (одинаковый key).
              if (video.id != null && prev.some((m) => m.id != null && String(m.id) === String(video.id))) return prev;
              return prev.map((m) => ((m as LiveMessage)._cid === w.cid ? { ...video, streaming: false } : m));
            });
            if (!sessionIdRef.current) {
              setSessionId(cand);
              try { window.dispatchEvent(new CustomEvent("chat:session-created", { detail: { id: cand, uid: cand, title: w.content.slice(0, 60), chat_mode: mode } })); } catch {}
            }
            refreshBalance();
            return;
          }
        } catch {}
        if (chatEpochRef.current !== epoch || Date.now() - startedAt >= VIDEO_WATCH_MAX_MS) return;
        schedule();
      }

      function schedule() {
        const id = window.setTimeout(() => {
          videoPollsRef.current.delete(id);
          void tick();
        }, VIDEO_WATCH_INTERVAL_MS);
        videoPollsRef.current.add(id);
      }

      schedule();
    },
    [mode, refreshBalance]
  );

  /* ---------- send ---------- */
  const sendMessage = useCallback(
    async (raw: string, opts?: { append?: boolean; attachments?: Message["attachments"]; extend?: string | null }) => {
      const content = raw.trim();
      if (!content) return;
      // Ответ ещё идёт — второй запрос не шлём (Enter/«Повторить» во время стрима).
      if (sendingRef.current) return;
      // Вложения — из композера; «Повторить» передаёт вложения исходного вопроса.
      const source = opts?.attachments ?? attachments;
      // Файл грузится или не загрузился — не отправляем молча без него.
      if (!opts?.attachments && source.some((a) => a?.status === "uploading" || a?.status === "error")) return;
      sendingRef.current = true;

      const gen = ++genRef.current;
      const stale = () => genRef.current !== gen;
      try { abortRef.current?.abort(); } catch {}
      const controller = new AbortController();
      abortRef.current = controller;
      // Метка «живого» пузыря ассистента: патчим по ней, а не по индексу.
      const live = `live-${gen}`;

      const readyAttachments = source
        .filter((a) => a && a.url)
        .map((a) => {
          const c = { ...a };
          delete c._lid;
          return c;
        });
      // Продление ролика — разовое: после отправки режим выключается (раньше
      // он залипал, и КАЖДЫЙ следующий ролик начинался с чужого кадра).
      // «Повторить» несёт ролик исходного вопроса сам (opts.extend, он хранится
      // на пузыре вопроса) и режим композера не расходует: иначе повтор
      // неудачного продления молча снимал новый отдельный ролик за деньги.
      const usedExtend = modelIsVideo ? (opts?.append ? opts.extend ?? null : extendVideoUrl) : null;
      if (!opts?.append && extendVideoUrl) setExtendVideoUrl(null);

      if (!opts?.append) {
        // Новый вопрос — «Повторить» снова про него, а не про «Продолжи.».
        continueFromRef.current = null;
        const userMsg: LiveMessage = {
          role: "user",
          content,
          attachments: readyAttachments.length ? [...readyAttachments] : undefined,
          ...(usedExtend ? { _extend: usedExtend } : {}),
        };
        setMessages((prev) => [...prev, userMsg]);
        setInput("");
        setAttachments([]);
      }

      // Продление не состоялось — возвращаем режим (удачное снимает его в done).
      const restoreExtend = () => {
        if (usedExtend) setExtendVideoUrl((cur) => cur ?? usedExtend);
      };

      // Запрос не дошёл до ответа — возвращаем текст и файлы в поле (если
      // человек не начал набирать новый), чтобы не набирать вопрос заново и не
      // отправить его потом без документа/фото.
      const restoreDraft = () => {
        restoreExtend();
        if (opts?.append) return;
        // Файлы — только вместе с текстом: к новому, уже набранному вопросу
        // чужой документ не подкладываем.
        const typed = inputRef.current.trim();
        const composerFree = !typed || typed === content;
        setInput((cur) => (cur.trim() ? cur : content));
        const files = source.filter((a) => a && a.url);
        if (composerFree && files.length) setAttachments((cur) => (cur.length ? cur : files));
      };

      // Helper: patch the live assistant message (found by its local tag).
      const patchAssistant = (patch: Partial<LiveMessage>, appendDelta?: string, appendReasoning?: string) => {
        setMessages((prev) => {
          const i = prev.findIndex((m) => (m as LiveMessage)._cid === live);
          if (i < 0) return prev;
          const out = [...prev];
          const cur = out[i];
          const curReasoning = ((cur.meta as any)?.reasoning as string) || "";
          // meta: при стриме reasoning — дописываем; при patch.meta (done) —
          // сохраняем уже накопленный reasoning, если бэк его не прислал.
          const meta =
            appendReasoning != null
              ? { ...(cur.meta || {}), reasoning: curReasoning + appendReasoning }
              : patch.meta !== undefined
              ? { ...(curReasoning ? { reasoning: curReasoning } : {}), ...patch.meta }
              : cur.meta;
          out[i] = {
            ...cur,
            ...patch,
            content: appendDelta != null ? (cur.content || "") + appendDelta : (patch.content ?? cur.content),
            meta,
          };
          return out;
        });
      };

      // Закрыть живой пузырь при ошибке/обрыве: пустой — убрать, с частью
      // ответа — оставить, но снять «печатает»/плейсхолдеры (раньше частичный
      // ответ так и висел с мигающим курсором).
      const finalizeLive = () => {
        setMessages((prev) => {
          const i = prev.findIndex((m) => (m as LiveMessage)._cid === live);
          if (i < 0) return prev;
          const cur = prev[i] as LiveMessage;
          const out = [...prev];
          const hasAtts = Array.isArray(cur.attachments) && cur.attachments.length > 0;
          if (!(cur.content || "").trim() && !hasAtts) out.splice(i, 1);
          else {
            const closed: LiveMessage = { ...cur, streaming: false, imagePending: false, videoPending: false };
            out[i] = closed;
          }
          return out;
        });
      };

      const pushError = (text: string, errOpts?: { noRetry?: boolean }) =>
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content: text, variant: "error", ...(errOpts?.noRetry ? { noRetry: true } : {}) } as LiveMessage,
        ]);

      // Связь оборвалась, пока готовилась картинка: сервер, скорее всего, её
      // доделал и списал кредиты — «Повторить» тут заплатил бы второй раз.
      const pushImageMaybeReady = () =>
        pushError(
          t("chat.error_network_image", {
            defaultValue:
              "Связь прервалась, пока создавалась картинка. Если она успела создаться, то появится в этом чате после обновления страницы — проверьте, прежде чем отправлять запрос снова.",
          }),
          { noRetry: true }
        );

      // Связь оборвалась или сервер ответил video_delayed, пока снималось
      // видео: сервер его доснимет сам — ждём. Это не ошибка: «Повторить»
      // здесь запустил бы второй платный ролик, пока первый ещё снимается.
      const showVideoStillComing = (text?: string, watch = true) => {
        const note: LiveMessage = {
          role: "assistant",
          content:
            text ||
            t("chat.video_still_generating", {
              defaultValue: "Видео ещё снимается и появится в этом чате. Можно не ждать на этой странице — оно сохранится в истории.",
            }),
          variant: "warning",
          _cid: live,
        };
        setMessages((prev) => {
          const i = prev.findIndex((m) => (m as LiveMessage)._cid === live);
          if (i < 0) return [...prev, note];
          const out = [...prev];
          out[i] = note;
          return out;
        });
        // Гостю историю не опросить (эндпоинт только для вошедших).
        if (!watch) return;
        watchForVideo({
          cid: live,
          sid: sessionId,
          content,
          knownSessions: chatsRef.current.map((c) => String(c.uid || c.id)),
          knownMsgIds: messagesRef.current.filter((m) => m.id != null).map((m) => String(m.id)),
        });
      };

      let authed = false;
      // Начал ли ответ приходить (текст/мысли/плейсхолдер картинки или видео).
      let sawOutput = false;
      let sawVideoPending = false;
      let sawImagePending = false;

      try {
        setLoading(true);
        const templates = (() => { try { return localStorage.getItem("ai-templates"); } catch { return null; } })();
        const payload: any = { message: content, templates, mode, model, stream: true };
        if (webSearch) payload.web_search = true;
        // Длительность ролика — только для видео-моделей. Бэкенд всё равно
        // примагничивает значение к списку, который поддерживает модель.
        if (modelIsVideo && videoSettings.duration) payload.video_duration = videoSettings.duration;
        if (modelIsVideo && videoSettings.resolution) payload.video_resolution = videoSettings.resolution;
        if (modelIsVideo && videoSettings.firstFrame) payload.video_first_frame = videoSettings.firstFrame;
        if (modelIsVideo && videoSettings.lastFrame) payload.video_last_frame = videoSettings.lastFrame;
        if (usedExtend) payload.extend_video_url = usedExtend;
        // Пропорции кадра — общее поле для видео и картинок: на сервере это
        // одна настройка. Если пользователь ничего не выбрал, сервер попробует
        // распознать её в тексте запроса («нарисуй вертикально»).
        if (videoSettings.aspectRatio) payload.aspect_ratio = videoSettings.aspectRatio;
        if (sessionId) payload.chat_id = sessionId;
        if (readyAttachments.length) payload.attachments = readyAttachments;
        if (i18n?.language) payload.lang = i18n.language;

        // Authenticated users go through the Bearer path. Guests send X-Guest-Id
        // and must NOT trigger the auth redirect, so guest errors are handled here.
        // ensureAccess: вкладка, открытая со вчера, — access истёк, обновляем
        // по refresh ДО решения «гость или нет» (иначе уходил гостевой запрос).
        authed = await ensureAccess();
        if (stale()) return;
        setIsAuthed(authed);
        const extraHeaders = authed ? undefined : { "X-Guest-Id": getGuestId() };

        // Append a live (empty) assistant bubble we'll fill from the stream.
        // No typing-effect animation: real deltas drive the text now.
        setAnimateIndex(null);
        setMessages((prev) => [...prev, { role: "assistant", content: "", streaming: true, _cid: live } as LiveMessage]);

        let streamErrored = false;
        let sawDelta = false;
        // done тоже успех: image-модели НЕ шлют текстовых дельт (картинка и
        // caption приходят одним done) — без этого флага после успешной
        // генерации картинки появлялся ложный пузырь «Произошла ошибка».
        let sawDone = false;

        const result = await streamChat(payload, {
          authed,
          extraHeaders,
          signal: controller.signal,
          onEvent: (ev) => {
            // Стрим уже не наш (новый чат/смена чата) — ничего не трогаем.
            if (stale()) return;
            if (ev.type === "delta") {
              sawDelta = true;
              sawOutput = true;
              patchAssistant({ streaming: true }, ev.delta);
            } else if (ev.type === "reasoning") {
              // «Мысли» reasoning-модели (DeepSeek R1) — копим отдельно от ответа.
              sawOutput = true;
              patchAssistant({ streaming: true }, undefined, ev.delta);
            } else if (ev.type === "sources") {
              const clean = (ev.sources || []).filter((s) => s && s.url) as ChatSource[];
              if (clean.length) patchAssistant({ sources: clean });
            } else if (ev.type === "image_pending") {
              // Готовится картинка (image-gen / авто-роутинг «нарисуй…») —
              // пузырь ассистента показывает серый плейсхолдер как в ChatGPT.
              sawOutput = true;
              sawImagePending = true;
              patchAssistant({ streaming: true, imagePending: true });
            } else if (ev.type === "video_pending") {
              // Готовится видео (video-gen) — пузырь ассистента показывает
              // видео-плейсхолдер («Видео создаётся… обычно 1–2 минуты»).
              sawOutput = true;
              sawVideoPending = true;
              patchAssistant({ streaming: true, videoPending: true });
            } else if (ev.type === "video_progress") {
              // keepalive-кадр (~каждые 5с) во время генерации видео — ничего не делаем.
            } else if (ev.type === "error") {
              streamErrored = true;
              // Ролик снимается дольше обычного: сервер довезёт его в этот чат
              // сам и спишет кредиты только тогда. Не ошибка и без «Повторить».
              if (ev.error_code === "video_delayed") {
                showVideoStillComing(ev.error, authed);
                return;
              }
              finalizeLive();
              // SSE error frame: route premium/insufficient/daily/guest to a modal;
              // fall back to an inline error bubble for everything else.
              const frame = { ...(ev.payload || {}), error_code: ev.error_code, error: ev.error };
              const consumed = handleErrorCode(frame, { authed });
              // Тексты ошибок сервер пишет по-русски. В EN/KG знакомые коды
              // показываем переводом, остальное — как прислал сервер (аудит 22.12.2026).
              if (!consumed) {
                const uiLang = String(i18n?.language || "ru").slice(0, 2);
                pushError(
                  uiLang !== "ru" && ev.error_code
                    ? t(`chat.err_code.${ev.error_code}`, { defaultValue: ev.error })
                    : ev.error,
                );
              }
              if (!sawOutput) restoreDraft();
              else restoreExtend();
            } else if (ev.type === "done") {
              sawDone = true;
              const p = ev.payload || {};
              // Продление удалось — режим композера больше не нужен (его могли
              // вернуть после прошлой неудачной попытки).
              if (usedExtend && p?.message) setExtendVideoUrl((cur) => (cur === usedExtend ? null : cur));
              // Finalize message metadata (id from server, etc.)
              const finalContent = typeof p?.message?.content === "string" ? p.message.content : undefined;
              const finalId = p?.message?.id;
              // Сохраняем метрику токенов в сообщение, чтобы показать под ответом
              // «сколько списано» (требование клиента). tokens_charged = списанные
              // кредиты (с учётом коэф. модели); total_tokens — сырьё провайдера.
              const usageMeta = (p?.message?.meta || {}) as Record<string, any>;
              const chargedTok =
                // ТОЛЬКО реально списанные кредиты. Раньше был фолбэк на total_tokens —
                // у гостей (кредиты не списываются) подпись показывала сырые ТОКЕНЫ
                // («90 кредитов» за «123») и пугала. Нет tokens_charged → нет подписи.
                typeof p.tokens_charged === "number" ? p.tokens_charged : undefined;
              // Вложения ассистента (сгенерированные картинки image-gen моделей):
              // бэк сохраняет их на сообщении, done.message их уже несёт.
              const finalAtts = Array.isArray(p?.message?.attachments) && p.message.attachments.length
                ? p.message.attachments
                : undefined;
              patchAssistant({
                streaming: false,
                imagePending: false,
                videoPending: false,
                ...(finalContent != null ? { content: finalContent } : {}),
                ...(finalId != null ? { id: finalId } : {}),
                ...(finalAtts ? ({ attachments: finalAtts } as any) : {}),
                meta: { ...usageMeta, tokens_charged: chargedTok },
              } as any);
              if (typeof p.balance_tokens === "number") setBalance(Math.max(0, p.balance_tokens));
              else if (authed) refreshBalance();
              if (typeof p.free_limit === "number") {
                setGuestFree({ used: Number(p.free_used) || 0, limit: Number(p.free_limit) || 0 });
              }
              const sessionMeta = (p.session ?? p?.message?.session ?? null) as { id?: string; uid?: string; title?: string } | null;
              const routeId = sessionMeta?.uid || sessionMeta?.id;
              if (!sessionId && sessionMeta && routeId) {
                // Привязываем созданную сессию → следующие сообщения идут в неё
                // (чат помнит контекст и учитывает ранее загруженные файлы).
                setSessionId(routeId);
                try { window.dispatchEvent(new CustomEvent("chat:session-created", { detail: { id: routeId, uid: sessionMeta.uid, title: sessionMeta.title || content.slice(0, 60), chat_mode: mode } })); } catch {}
              }
            }
          },
        });

        if (stale()) return;

        /* ---------- non-stream fallback (402/401-before-stream or plain JSON) ---------- */
        if (!result.isStream) {
          finalizeLive();
          const data = (result.json as any) || {};

          // Route any known refusal (error_code) to the matching modal.
          if (handleErrorCode(data, { authed })) {
            restoreDraft();
            return;
          }

          // Legacy / status-only fallbacks (older backend without error_code).
          if (!authed && result.status === 401) {
            setGuestLimitOpen(true);
            restoreDraft();
            return;
          }
          if (result.status === 402) {
            setPaywall({ reason: "insufficient_tokens" });
            restoreDraft();
            return;
          }
          if (!result.ok) {
            const msg = (data?.detail || data?.error || t("chat.error_request_failed", { defaultValue: "Запрос не выполнен." })).toString();
            pushError(msg);
            restoreDraft();
            return;
          }

          const assistantContent = data.response || "";
          if (typeof data.balance_tokens === "number") setBalance(Math.max(0, data.balance_tokens));
          else if (authed) refreshBalance();
          if (data.guest && typeof data.free_limit === "number") {
            setGuestFree({ used: Number(data.free_used) || 0, limit: Number(data.free_limit) || 0 });
          }

          if (!assistantContent) {
            pushError(t("chat.error_generic", { defaultValue: "Произошла ошибка." }));
          } else {
            const srcs = Array.isArray(data.sources) ? (data.sources.filter((s: any) => s && s.url) as ChatSource[]) : undefined;
            setMessages((prev) => {
              const next = [...prev, { role: "assistant", content: assistantContent, sources: srcs } as Message];
              setAnimateIndex(next.length - 1); // keep the typing-effect for the non-stream path
              return next;
            });
          }

          const sessionMeta = (data.session ?? null) as { id?: string; uid?: string; title?: string } | null;
          const routeId = sessionMeta?.uid || sessionMeta?.id;
          if (!sessionId && sessionMeta && routeId) {
            setSessionId(routeId);
            try { window.dispatchEvent(new CustomEvent("chat:session-created", { detail: { id: routeId, uid: sessionMeta.uid, title: sessionMeta.title || content.slice(0, 60), chat_mode: mode } })); } catch {}
          }
          return;
        }

        /* ---------- post-stream cleanup ---------- */
        if (streamErrored) {
          // Error already surfaced and the live bubble closed; nothing to finalize.
        } else if (!sawDone && sawVideoPending && authed) {
          // Стрим закрылся без done посреди съёмки — ролик, скорее всего, ещё будет.
          showVideoStillComing();
        } else if (!sawDelta && !sawDone) {
          finalizeLive();
          if (sawImagePending && authed) pushImageMaybeReady();
          else pushError(t("chat.error_generic", { defaultValue: "Произошла ошибка." }));
          if (!sawOutput) restoreDraft();
          else restoreExtend();
        } else {
          // Ensure the bubble isn't left in a streaming state if `done` never arrived.
          patchAssistant({ streaming: false, imagePending: false, videoPending: false });
        }
      } catch (e) {
        // Сами оборвали (новый чат/смена чата/уход со страницы) — это не ошибка.
        if (stale() || controller.signal.aborted) return;
        console.error("chat request failed", e);
        if (sawVideoPending && authed) {
          showVideoStillComing();
          return;
        }
        // Частичный ответ оставляем (без «печатает»), пустой пузырь убираем.
        finalizeLive();
        if (sawImagePending && authed) pushImageMaybeReady();
        else pushError(t("chat.error_network", { defaultValue: "Сетевая ошибка." }));
        if (!sawOutput) restoreDraft();
        else restoreExtend();
      } finally {
        if (!stale()) {
          sendingRef.current = false;
          abortRef.current = null;
          setLoading(false);
        }
      }
    },
    // modelIsVideo/videoDuration ОБЯЗАТЕЛЬНЫ в зависимостях: без них колбэк
    // замыкается на начальные значения (false/null), и выбранная длительность
    // не попадала в запрос — видео всегда генерировалось дефолтными 5 секундами.
    [attachments, sessionId, i18n.language, mode, model, webSearch, modelIsVideo, videoSettings, extendVideoUrl, refreshBalance, setBalance, t, handleErrorCode, watchForVideo]
  );

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    sendMessage(input);
  };

  const handleRetry = useCallback(() => {
    // Последний вопрос берём из самой переписки: раньше «Повторить» помнил
    // только отправленное на этой странице — в чате, открытом из истории или
    // после перезагрузки, кнопка молча ничего не делала. После «Продолжить»
    // повторяем само продолжение (см. planRetry).
    if (sendingRef.current) return;
    const plan = planRetry(
      messages,
      continueFromRef.current,
      t("chat.actions.continue_prompt", { defaultValue: "Продолжи." })
    );
    if (!plan) return;
    if (!plan.isContinue) {
      continueFromRef.current = null;
      // Текст и файлы, возвращённые в поле после ошибки, больше не нужны.
      const urls = new Set(plan.attachments.map((a) => a?.url).filter(Boolean));
      setInput((cur) => (cur.trim() === plan.content ? "" : cur));
      setAttachments((cur) => (cur.length && cur.every((a) => a?.url && urls.has(a.url)) ? [] : cur));
    }
    // Убираем всё после вопроса (прошлый ответ или пузырь ошибки) и шлём заново
    // с теми же вложениями и тем же продлеваемым роликом.
    setMessages((prev) => prev.slice(0, plan.keep));
    sendMessage(plan.content, { append: true, attachments: plan.attachments, extend: plan.extend });
  }, [messages, sendMessage, t]);

  const handleContinue = useCallback(() => {
    if (sendingRef.current) return;
    // «Продолжить» не добавляет пузыря вопроса — запоминаем, откуда пошло
    // продолжение, чтобы «Повторить» не стёр продолжаемый ответ.
    continueFromRef.current = messages.length;
    sendMessage(t("chat.actions.continue_prompt", { defaultValue: "Продолжи." }), { append: true, attachments: [] });
  }, [messages.length, sendMessage, t]);

  const handleFeedback = useCallback((index: number, value: "up" | "down") => {
    const msg = messages[index] as any;
    const id = msg?.id;
    if (id == null) return;
    fetchData("ai/chat/feedback/", "POST", { message_id: id, value }, true).catch(() => {});
  }, [messages]);

  const newChat = () => {
    // Обрываем недописанный ответ и ожидание видео: иначе стрим прошлого
    // диалога дописывался в новый, пустой чат.
    abortActive();
    stopVideoWatch();
    setExtendVideoUrl(null);
    continueFromRef.current = null;
    if (chatId) {
      router.push(CHAT_PATH);
    } else {
      // Новый чат на стартовом /chat: сбрасываем активную сессию, иначе следующее
      // сообщение прилепится к предыдущему диалогу.
      setSessionId(undefined);
      setMessages([]);
      setInput("");
      setAttachments([]);
    }
  };

  // Чат удалили в меню. Открытый сейчас — сбрасываем сессию: раньше на стартовом экране
  // sessionId оставался, и следующее сообщение уходило в удалённый чат.
  const handleChatDeleted = useCallback(
    (id: string, wasActive: boolean) => {
      setChats((prev) => prev.filter((c) => String(c.uid || c.id) !== id));
      if (!wasActive) return;
      abortActive();
      stopVideoWatch();
      continueFromRef.current = null;
      setSessionId(undefined);
      setMessages([]);
      setExtendVideoUrl(null);
    },
    [abortActive, stopVideoWatch]
  );

  // Композер чата (поле ввода) — единый узел: на старте он рендерится в герое
  // сразу под слоганом (виден без прокрутки), в диалоге — снизу. Под полем —
  // счётчик бесплатных сообщений гостя.
  const composerNode = (
    <>
      {/* Режим продления: без явной плашки непонятно, почему следующий ролик
          начнётся с чужого кадра, и как из этого режима выйти. */}
      {extendVideoUrl && modelIsVideo && (
        <div className="mb-2 flex items-center gap-2 rounded-xl border border-accent/40 bg-accent-soft px-3 py-2">
          <FiFilm className="shrink-0 text-accent-strong" />
          <p className="min-w-0 flex-1 text-xs text-foreground leading-snug">
            {t("chat.video.extend_hint", {
              defaultValue: "Продолжаем ролик: опишите, что происходит дальше",
            })}
          </p>
          <button
            type="button"
            onClick={() => setExtendVideoUrl(null)}
            className="shrink-0 rounded-lg p-1 text-muted hover:text-foreground cursor-pointer"
            aria-label={t("common.cancel", { defaultValue: "Отмена" })}
          >
            <FiX />
          </button>
        </div>
      )}
      <ChatComposer
        input={input}
        setInput={setInput}
        onSubmit={handleSubmit}
        disabled={loading}
        attachments={attachments}
        setAttachments={setAttachments}
        model={model}
        onModelChange={(id, m) => { setModel(id); setModelVision(m?.supports_vision); setModelIsVideo((m?.category || "") === "video"); setModelIsImageEdit((m?.category || "") === "image"); setVideoSettings({ duration: null, resolution: null, aspectRatio: null, firstFrame: null, lastFrame: null }); }}
        autoFocus={!started}
        focusSignal={focusSignal}
        webSearch={webSearch}
        onToggleWebSearch={setWebSearch}
        menuDirection={started ? "up" : "down"}
        modelSupportsVision={modelVision}
        modelIsVideo={modelIsVideo}
        modelIsImageEdit={modelIsImageEdit}
        videoSettings={videoSettings}
        onVideoSettingsChange={patchVideoSettings}
        canAttach={isAuthed}
      />
      {guestFree && guestFree.limit > 0 && (
        <p className="text-center text-xs text-muted-2 mt-2">
          {t("guest.free_remaining", {
            defaultValue: "Осталось {{count}} из {{limit}} бесплатных сообщений",
            count: Math.max(0, guestFree.limit - guestFree.used),
            limit: guestFree.limit,
          })}
        </p>
      )}
    </>
  );

  // На /dashboard/text-chat (heroSlot не передают — см. ClientDashboard.tsx)
  // держим чат на полную высоту экрана ВСЕГДА, даже до первого сообщения —
  // это воссоздаёт эффект «две страницы в одной» (просьба клиента,
  // 24.07.2026 вечером): статья+футер полностью под первым экраном, их
  // открывает только осознанный скролл вниз. На главной (heroSlot есть —
  // Hero уже занимает верх экрана) это НЕ нужно и раньше давало пустой
  // чёрный провал под коротким контентом — там высота остаётся
  // content-driven (min-h вместо жёсткого height).
  const forceFullHeight = started || hydrating || !heroSlot;

  return (
    <>
      <div
      className={
        "flex flex-col bg-background text-foreground" +
        (forceFullHeight ? "" : " min-h-[60vh] sm:min-h-[70vh]")
      }
      style={forceFullHeight ? { height: viewportH } : undefined}
    >
      {/* Top bar. pt = safe-area-inset-top: в установленном PWA (statusBarStyle
          black-translucent) контент рисуется ПОД системной строкой iOS — без
          этого отступа лого/баланс налезали на время и зарядку. Высота = ряд
          + вырез, ряд остаётся 3.5rem и центрируется ниже статус-бара. */}
      <header className="flex items-center justify-between px-3 sm:px-4 h-[calc(3.5rem_+_env(safe-area-inset-top,0px))] pt-[env(safe-area-inset-top,0px)] border-b border-border shrink-0">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            className="w-10 h-10 grid place-items-center rounded-lg text-muted hover:text-foreground hover:bg-surface-2 cursor-pointer"
            title={t("chat.menu", { defaultValue: "Меню" })}
          >
            <FiMenu className="text-xl" />
          </button>
          {/* Переключатель валюты (ТЗ Fara 03.12.2026) виден сразу, без меню. На телефоне
              шапка не вмещает логотип, переключатель и баланс с подписью — логотип
              (он же есть в меню) показываем только там, где хватает ширины. */}
          <a href="/" className="hidden min-[440px]:flex items-center gap-2">
            <EsaiLogo className="h-6 w-auto" />
          </a>
          <CurrencyToggle size="sm" />
        </div>
        <div className="flex items-center gap-2">
          {/* Подпись под кнопкой, а не рядом: на телефоне справа остаётся около
              сотни пикселей, и строка в один ряд с кнопкой упёрлась бы в «+».
              Кнопка (32px) и подпись (15px) вместе укладываются в 56px шапки,
              поэтому она не выросла. */}
          {isAuthed ? (
            <div className="flex flex-col items-end gap-0.5">
              <button
                type="button"
                onClick={() => setTopUpOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-2 hover:border-accent/60 text-sm px-3 py-1.5 cursor-pointer"
                title={t("balance.topup", { defaultValue: "Пополнить" })}
              >
                <FiZap className="text-accent" />
                <span className="font-medium">{(balance ?? 0).toLocaleString()}</span>
                {/* Оплаченная часть баланса в деньгах — ориентир, не сумма к возврату.
                    На телефоне в шапке не помещается: там она в меню и в профиле. */}
                {paidMoney && (
                  <span
                    className="hidden sm:inline text-xs text-muted tabular-nums"
                    title={t("money.balance_note")}
                  >
                    · {paidMoney}
                  </span>
                )}
              </button>
              <button
                type="button"
                onClick={() => setTopUpOpen(true)}
                className="text-xs leading-tight font-medium text-accent hover:text-accent-strong whitespace-nowrap cursor-pointer"
              >
                {t("chat.topbar.topup_hint", { defaultValue: "→ Пополнить баланс" })}
              </button>
            </div>
          ) : (
            // Гость: вместо баланса «0» — заметная кнопка «Войти» и под ней
            // напоминание про ежедневные кредиты (бонус за регистрацию убран).
            <div className="flex flex-col items-end gap-0.5">
              <a
                href="/auth/signin"
                className="inline-flex items-center rounded-full bg-accent text-on-accent text-sm font-semibold px-4 py-1.5 hover:bg-accent-strong transition-colors"
              >
                {t("auth.login", { defaultValue: "Войти" })}
              </a>
              <a
                href="/auth/signin"
                className="text-xs leading-tight font-medium text-accent hover:text-accent-strong whitespace-nowrap"
              >
                {t("chat.topbar.guest_bonus", { defaultValue: "+ Кредиты ежедневно" })}
              </a>
            </div>
          )}
          <button
            type="button"
            onClick={newChat}
            className="w-10 h-10 grid place-items-center rounded-lg text-muted hover:text-foreground hover:bg-surface-2 cursor-pointer"
            title={t("chat.new_chat", { defaultValue: "Новый чат" })}
          >
            <FiPlus className="text-xl" />
          </button>
        </div>
      </header>

      {!started && !hydrating && heroSlot}

      {/* Body */}
      <main className="flex-1 min-h-0 flex flex-col px-3 sm:px-4">
        {started ? (
          <>
            <ChatMessages
              messages={messages}
              loading={loading}
              animateIndex={animateIndex}
              onRetry={handleRetry}
              onContinue={handleContinue}
              onFeedback={handleFeedback}
              onExtendVideo={(url) => {
                // Запоминаем исходник и подсказываем, что писать дальше —
                // сама генерация начнётся после отправки сообщения.
                setExtendVideoUrl(url);
                setInput("");
                setFocusSignal((n) => n + 1);
              }}
            />
            {/* Предложение включить уведомления о ежедневных кредитах —
                показывается один раз, ПОСЛЕ первого ответа ИИ (см.
                PushPromptBanner: раньше подписаться можно было только через
                переключатель в боковом меню, туда доходили единицы). */}
            <div className="shrink-0">
              <PushPromptBanner
                authed={isAuthed}
                ready={!loading && messages.some((m) => m.role === "assistant")}
              />
            </div>
            {/* Composer внизу в режиме диалога */}
            <div className="pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2 shrink-0">{composerNode}</div>
          </>
        ) : hydrating ? (
          // Загрузка истории открываемого чата — спиннер вместо стартового экрана
          // (иначе на медленном интернете мелькала «главная»).
          <div className="flex-1 grid place-items-center">
            <span className="inline-block w-8 h-8 rounded-full border-2 border-border border-t-accent animate-spin" />
          </div>
        ) : (
          // Стартовый экран: композер сразу под слоганом (виден без прокрутки),
          // быстрые действия и сценарии — ниже (ТЗ клиента: «чат вверх»).
          <StartScreen
            onUsePrompt={(text) => { setInput(text); setFocusSignal((n) => n + 1); }}
            composerSlot={composerNode}
            belowComposerSlot={belowComposerSlot}
            // На видео- и картиночной модели готовые подсказки прячем: они все
            // текстовые («Написать статью», «Перевести текст»), выбранной
            // модели не подходят и только оттесняют вниз панель параметров
            // ролика и баннер студии (просьба клиента).
            showQuickPrompts={showQuickPrompts && !modelIsVideo && !modelIsImageEdit}
            // Прижимаем содержимое к низу ровно там, где чат растянут на весь
            // экран (нет heroSlot → forceFullHeight выше): иначе под баннером
            // студии зияла пустота до футера. На главной высота задаётся
            // содержимым, прижимать нечего.
            bottomAligned={!heroSlot}
            keyboardOpen={keyboardOpen}
          />
        )}
      </main>

      {/* Drawer + modals */}
      <ChatSidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        chats={chats}
        // sessionId, а не chatId: на /chat чат создаётся первым сообщением и
        // chatId там всегда пуст — удаление такого чата не сбрасывало сессию.
        activeChatId={sessionId}
        balance={balance}
        onTopUp={() => setTopUpOpen(true)}
        onNewChat={newChat}
        onChatDeleted={handleChatDeleted}
        authed={isAuthed}
      />
      <TopUpModal open={topUpOpen} onClose={() => setTopUpOpen(false)} />
      <PaywallModal
        context={paywall}
        onClose={() => setPaywall(null)}
        onTopUp={() => setTopUpOpen(true)}
      />
      <GuestLimitModal open={guestLimitOpen} onClose={() => setGuestLimitOpen(false)} />
      </div>

      {/* Всё, что идёт ПОД чатом (маркетинговые блоки, футер), живёт здесь —
          и скрывается, как только начался диалог. Иначе после первого
          сообщения чат разворачивался на весь экран, но страница всё равно
          прокручивалась вниз к «Популярным моделям» и футеру (жалоба
          клиента: «после первого промта должен быть только чат»).
          Рендерится СНАРУЖИ контейнера чата: внутри он попал бы в бокс
          высотой 100dvh и сам стал бы прокручиваемым. */}
      {!started && !hydrating && belowChatSlot}
    </>
  );
}
