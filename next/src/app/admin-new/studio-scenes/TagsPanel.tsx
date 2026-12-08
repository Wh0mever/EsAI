"use client";

import { useCallback, useId, useRef, useState } from "react";
import { FiChevronDown, FiChevronRight, FiEdit2, FiPlus, FiTrash2 } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { CARD, INPUT, Switch, btn, chip } from "../vstudio-showcase/parts";
import TagDialog from "./TagDialog";
import {
  KIND_LABEL,
  searchTree,
  tagFullName,
  tagHidden,
  tagName,
  treeSummary,
  type TagCount,
  type TagIndex,
} from "./catalogAdmin";
import { ChipGroup } from "./sceneParts";
import {
  TAGS_PATH,
  TAG_KINDS,
  errorText,
  parseTag,
  tagPath,
  type Limits,
  type Tag,
  type TagFilter,
  type TagKind,
  type TechniqueFilter,
} from "./scenesAdmin";

type Props = {
  index: TagIndex;
  /** Сцен у рубрики — по списку страницы, без архива. */
  counts: ReadonlyMap<number, TagCount>;
  limits: Limits;
  /** Рубрика и приём, по которым сейчас отфильтрован список сцен. */
  activeTag: TagFilter;
  activeTechnique: TechniqueFilter;
  /** Показать сцены рубрики (повторно — снять фильтр). */
  onShow: (tag: Tag) => void;
  /** Рубрика с сервера; moved — её перенесли в другую категорию, и сервер поменял рубрики сцен. */
  onSaved: (tag: Tag, moved: boolean) => void;
  onDeleted: (tag: Tag) => void;
  /** Ответ сервера не разобрать — перечитать страницу. */
  onReload: () => void;
  notify: (tone: "ok" | "fail", text: string) => void;
};

type DialogState = { seq: number; kind: TagKind; tag: Tag | null; parentId: number | null };

const KINDS = TAG_KINDS.map((key) => ({ key, label: KIND_LABEL[key] }));

/**
 * Рубрики библиотеки (ТЗ «300 сцен»): форматы и темы — категории с подтемами,
 * сценарные приёмы — плоский список. Завести, переименовать, перенести подтему,
 * скрыть с сайта, удалить неиспользуемую. Рубрик под три сотни — блок свёрнут,
 * пока его не откроют.
 */
export default function TagsPanel({
  index,
  counts,
  limits,
  activeTag,
  activeTechnique,
  onShow,
  onSaved,
  onDeleted,
  onReload,
  notify,
}: Props) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<TagKind>("format");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(new Set());
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set());
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const seq = useRef(0);
  const bodyId = useId();

  const searching = query.trim() !== "";
  const nodes = searchTree(index.tree[kind], query);

  const lock = (id: number, on: boolean) =>
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const flip = (id: number) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const toggleVisible = async (tag: Tag, visible: boolean) => {
    lock(tag.id, true);
    const res = await fetchData<unknown>(tagPath(tag.id), "PATCH", { is_active: visible }, true);
    lock(tag.id, false);
    const saved = res.ok ? parseTag(res.data) : null;
    if (!saved) {
      if (res.ok) onReload();
      else notify("fail", errorText(res, "Не удалось сохранить рубрику"));
      return;
    }
    onSaved(saved, false);
    notify(
      "ok",
      visible
        ? `Рубрика снова на сайте: «${saved.title}».`
        : `Рубрика скрыта: «${saved.title}». Сцены и их разметка остались.`,
    );
  };

  const remove = async (tag: Tag) => {
    const subs = index.family.get(tag.id)?.length ?? 0;
    if (subs > 0) {
      notify("fail", `У категории «${tag.title}» есть подтемы (${subs}) — сначала удалите их или перенесите в другую категорию.`);
      return;
    }
    const used = counts.get(tag.id)?.total ?? 0;
    if (used > 0) {
      notify("fail", `Рубрика «${tagFullName(tag, index)}» есть у сцен (${used}) — удалить нельзя. Скройте её: с сайта она пропадёт, а разметка сцен сохранится.`);
      return;
    }
    if (!confirm(`Удалить рубрику «${tagFullName(tag, index)}» насовсем? Вернуть её будет нельзя.`)) return;
    lock(tag.id, true);
    const res = await fetchData<unknown>(tagPath(tag.id), "DELETE", undefined, true);
    lock(tag.id, false);
    if (!res.ok) {
      // 409 — рубрика есть у сцен в архиве или у категории появились подтемы: текст сервера объяснит.
      notify("fail", errorText(res, "Не удалось удалить рубрику"));
      if (res.status === 404) onReload();
      return;
    }
    onDeleted(tag);
    notify("ok", `Рубрика удалена: «${tag.title}».`);
  };

  const submit = async (state: DialogState, body: Record<string, unknown>): Promise<string | null> => {
    const editing = state.tag;
    const res = await fetchData<unknown>(
      editing ? tagPath(editing.id) : TAGS_PATH,
      editing ? "PATCH" : "POST",
      body,
      true,
    );
    if (!res.ok) return errorText(res, editing ? "Не удалось сохранить рубрику" : "Не удалось создать рубрику");
    const saved = parseTag(res.data);
    if (!saved) {
      onReload();
      return null;
    }
    onSaved(saved, editing !== null && "parent_id" in body);
    const parentId = saved.parentId;
    if (parentId !== null) setExpanded((prev) => new Set(prev).add(parentId));
    notify("ok", editing ? `Рубрика сохранена: «${saved.title}».` : `Рубрика создана: «${saved.title}».`);
    return null;
  };

  const openCreate = (parentId: number | null) =>
    setDialog({ seq: ++seq.current, kind, tag: null, parentId: kind === "technique" ? null : parentId });
  const openEdit = (tag: Tag) => setDialog({ seq: ++seq.current, kind: tag.kind, tag, parentId: tag.parentId });
  // Ссылка постоянная: окно вешает на неё Escape.
  const closeDialog = useCallback(() => setDialog(null), []);

  const row = (tag: Tag, sub: boolean, subs: number) => {
    const count = counts.get(tag.id) ?? { total: 0, published: 0 };
    const hidden = tagHidden(tag, index);
    const locked = busy.has(tag.id);
    const active = tag.kind === "technique" ? activeTechnique === tag.id : activeTag === tag.id;
    const name = sub ? tag.title || tag.slug : tagName(tag);
    const isOpen = searching || expanded.has(tag.id);
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2">
        {!sub && subs > 0 ? (
          <button
            type="button"
            onClick={() => flip(tag.id)}
            disabled={searching}
            aria-expanded={isOpen}
            aria-controls={`${bodyId}-${tag.id}`}
            aria-label={`${isOpen ? "Свернуть" : "Показать"} подтемы «${tag.title || tag.slug}»`}
            className="-ml-1 flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted hover:text-foreground disabled:cursor-default"
          >
            {isOpen ? <FiChevronDown className="h-4 w-4" aria-hidden /> : <FiChevronRight className="h-4 w-4" aria-hidden />}
          </button>
        ) : (
          !sub && tag.kind !== "technique" && <span className="-ml-1 w-9 shrink-0" aria-hidden />
        )}
        <div className="min-w-0 flex-1 basis-48">
          <span className={`break-words text-sm ${hidden ? "text-muted" : "text-foreground"}`}>{name}</span>
          <span className="ml-2 inline-block text-[11px] text-muted-2">
            {hidden ? "скрыта · " : ""}сцен: {count.total}
            {tag.kind === "technique" ? ` · опубликовано: ${count.published}` : ` · видно на сайте: ${count.published}`}
            {subs > 0 ? ` · подтем: ${subs}` : ""}
          </span>
        </div>
        <button
          type="button"
          onClick={() => onShow(tag)}
          aria-pressed={active}
          title={active ? "Снять фильтр по этой рубрике" : "Показать в списке сцены с этой рубрикой"}
          className={`${chip(active)} min-h-9`}
        >
          Сцены
        </button>
        <Switch
          on={tag.visible}
          label="Показана"
          title={
            tag.kind === "technique"
              ? "Приёмы на сайте не видны; скрытый остаётся у сцен"
              : "Скрытая рубрика пропадает из фильтров библиотеки"
          }
          disabled={locked}
          onChange={(visible) => void toggleVisible(tag, visible)}
        />
        {!sub && tag.kind !== "technique" && (
          <button type="button" onClick={() => openCreate(tag.id)} disabled={locked} className={`${btn()} min-h-9`}>
            <FiPlus className="h-3.5 w-3.5" aria-hidden />
            Подтема
          </button>
        )}
        <button type="button" onClick={() => openEdit(tag)} disabled={locked} className={`${btn()} min-h-9`}>
          <FiEdit2 className="h-3.5 w-3.5" aria-hidden />
          Изменить
        </button>
        <button
          type="button"
          onClick={() => void remove(tag)}
          disabled={locked}
          title="Удалить рубрику, которой нет ни у одной сцены"
          aria-label={`Удалить рубрику «${tagFullName(tag, index)}»`}
          className={`${btn("danger")} min-h-9`}
        >
          <FiTrash2 className="h-3.5 w-3.5" aria-hidden />
        </button>
      </div>
    );
  };

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-2">
        <h2 className="text-base font-semibold">Рубрики</h2>
        <span className="min-w-0 flex-1 basis-60 text-xs text-muted-2">
          Форматы и темы — две независимые разметки: по ним посетители фильтруют библиотеку. Сценарный приём — пометка
          для команды, на сайте не виден.
        </span>
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          aria-controls={bodyId}
          className={`${btn()} min-h-9`}
        >
          {open ? "Свернуть" : "Открыть рубрики"}
        </button>
      </div>
      <p className="text-xs text-muted-2">
        Форматы: {treeSummary(index, "format")} · Темы: {treeSummary(index, "theme")} · Сценарные приёмы:{" "}
        {treeSummary(index, "technique")}
      </p>

      {open && (
        <div id={bodyId} className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <ChipGroup label="Направление рубрик" options={KINDS} value={kind} onChange={setKind} />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Найти рубрику"
              aria-label="Найти рубрику"
              // min-w-40: на телефоне поиск уходит на свою строку, а не сжимается до «Най».
              className={`${INPUT} min-h-9 min-w-40 flex-1 sm:w-64 sm:flex-none`}
            />
            <button type="button" onClick={() => openCreate(null)} className={`${btn()} min-h-9 sm:ml-auto`}>
              <FiPlus className="h-3.5 w-3.5" aria-hidden />
              {kind === "technique" ? "Новый приём" : "Новая категория"}
            </button>
          </div>

          {nodes.length === 0 ? (
            <div className={`${CARD} p-4 text-sm text-muted-2`}>
              {searching ? "Ничего не нашлось." : `${KIND_LABEL[kind]}: пока пусто — заведите первую рубрику.`}
            </div>
          ) : (
            <ul className={`${CARD} divide-y divide-border`}>
              {nodes.map((node) => {
                const isOpen = searching || expanded.has(node.tag.id);
                const total = index.family.get(node.tag.id)?.length ?? 0;
                return (
                  <li key={node.tag.id}>
                    {row(node.tag, false, total)}
                    {isOpen && node.subs.length > 0 && (
                      <ul id={`${bodyId}-${node.tag.id}`} className="ml-7 border-l border-border pb-1">
                        {node.subs.map((sub) => (
                          <li key={sub.id}>{row(sub, true, 0)}</li>
                        ))}
                      </ul>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}

      {dialog && (
        <TagDialog
          key={dialog.seq}
          kind={dialog.kind}
          tag={dialog.tag}
          parentId={dialog.parentId}
          index={index}
          limits={limits}
          onSubmit={(body) => submit(dialog, body)}
          onClose={closeDialog}
        />
      )}
    </section>
  );
}
