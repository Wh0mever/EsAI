"use client";

import { useState } from "react";
import { FiUpload } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { btn } from "../vstudio-showcase/parts";
import Dialog from "./Dialog";
import {
  IMPORT_FIELDS,
  changeText,
  importApplicable,
  importFileError,
  importSummary,
  parseImportReport,
  type ImportReport,
  type TagIndex,
} from "./catalogAdmin";
import { IMPORT_PATH, errorText, type AudienceOption } from "./scenesAdmin";

type Props = {
  index: TagIndex;
  audiences: AudienceOption[];
  /** Файл применён: страница перечитывает список. */
  onApplied: () => void;
  /** Ссылка постоянная: на неё вешается Escape. */
  onClose: () => void;
};

/**
 * Импорт сцен из CSV или JSON (POST import/). Сначала проверка — сервер
 * прогоняет файл и откатывает всё назад, показывая, что изменится; записывает
 * только «Применить» — тот же файл ещё раз, уже всерьёз.
 */
export default function ImportDialog({ index, audiences, onApplied, onClose }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [check, setCheck] = useState<ImportReport | null>(null);
  const [applied, setApplied] = useState<ImportReport | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const send = async (chosen: File, dryRun: boolean): Promise<ImportReport | null> => {
    const form = new FormData();
    form.append("file", chosen, chosen.name);
    form.append("dry_run", dryRun ? "1" : "0");
    const res = await fetchData<unknown>(IMPORT_PATH, "POST", form, true);
    const report = res.ok ? parseImportReport(res.data) : null;
    if (!report) setError(errorText(res, dryRun ? "Не удалось проверить файл" : "Не удалось применить файл"));
    return report;
  };

  const choose = async (chosen: File) => {
    setError(null);
    setCheck(null);
    setApplied(null);
    const problem = importFileError(chosen);
    if (problem) {
      setFile(null);
      setError(problem);
      return;
    }
    setFile(chosen);
    setBusy("Проверяю файл…");
    const report = await send(chosen, true);
    setBusy(null);
    if (report) setCheck(report);
  };

  const apply = async () => {
    if (!file || !check || busy || importApplicable(check) === 0) return;
    setBusy("Применяю…");
    setError(null);
    const report = await send(file, false);
    setBusy(null);
    if (!report) return;
    setApplied(report);
    onApplied();
  };

  const submit = () => {
    if (applied || !check) onClose();
    else void apply();
  };

  const report = applied ?? check;
  const ready = check !== null && applied === null;
  const count = check ? importApplicable(check) : 0;

  return (
    <Dialog
      wide
      title="Загрузить сцены из файла"
      subtitle="CSV или JSON — такой же, как из «Выгрузить»."
      busy={busy !== null}
      onClose={onClose}
      onSubmit={submit}
      error={error}
      footer={
        ready ? (
          <>
            <button type="button" onClick={onClose} disabled={busy !== null} className={btn("plain", "lg")}>
              Отмена
            </button>
            <button type="submit" disabled={busy !== null || count === 0} className={btn("primary", "lg")}>
              {busy ?? (count > 0 ? `Применить (${count})` : "Нечего применять")}
            </button>
          </>
        ) : (
          <button type="submit" disabled={busy !== null} className={btn(applied ? "primary" : "plain", "lg")}>
            {busy ?? (applied ? "Готово" : "Закрыть")}
          </button>
        )
      }
    >
      {!applied && (
        <>
          <ul className="list-disc space-y-1 pl-5 text-xs text-muted">
            <li>Сцены находятся по коду (колонка slug). Незнакомый код — новая сцена-черновик, ей нужно название.</li>
            <li>Пустая ячейка ничего не меняет. Чтобы убрать сценарный приём — поставьте «-».</li>
            <li>
              Форматы и темы — коды рубрик или «Категория / Подтема» через «;». Заполненная колонка заменяет рубрики
              этого направления целиком.
            </li>
            <li>Импорт не публикует: публикация — только в панели, с промптом, превью и отметкой теста.</li>
            <li>До 2 МБ и 1000 строк. Сначала — проверка: ничего не запишется, пока вы не нажмёте «Применить».</li>
          </ul>

          <label
            className={`${btn("plain", "lg")} relative w-full hover:text-foreground focus-within:border-accent sm:w-auto ${
              busy !== null ? "pointer-events-none opacity-50" : ""
            }`}
          >
            <FiUpload className="h-4 w-4" aria-hidden />
            {file ? "Выбрать другой файл" : "Выбрать файл CSV или JSON"}
            <input
              type="file"
              accept=".csv,.json,text/csv,application/json"
              disabled={busy !== null}
              className="sr-only"
              onChange={(e) => {
                const chosen = e.currentTarget.files?.[0] ?? null;
                // Тот же файл ещё раз (поправили и сохранили) — тоже выбор: без сброса браузер промолчит.
                e.currentTarget.value = "";
                if (chosen) void choose(chosen);
              }}
            />
          </label>
          {file && <p className="break-words text-xs text-muted-2">Файл: {file.name}</p>}
        </>
      )}

      {report && <ReportView report={report} index={index} audiences={audiences} />}
    </Dialog>
  );
}

function ReportView({
  report,
  index,
  audiences,
}: {
  report: ImportReport;
  index: TagIndex;
  audiences: AudienceOption[];
}) {
  const shown = report.preview.length;
  const total = report.created + report.updated;
  return (
    <div className="space-y-3">
      <p role="status" className="text-sm text-foreground">
        {report.dryRun ? "Проверка: " : "Готово. "}
        {importSummary(report)}
      </p>

      {report.errors.length > 0 && (
        <div>
          <p className="text-xs text-status-fail">
            {report.dryRun ? "Эти строки не запишутся — поправьте их в файле:" : "Не записались:"}
          </p>
          <ul className="mt-1 max-h-40 space-y-0.5 overflow-y-auto rounded-xl border border-status-fail/30 bg-status-fail/5 px-3 py-2 text-xs">
            {report.errors.map((item, i) => (
              <li key={`${item.row}-${i}`}>
                <span className="text-muted-2">Строка {item.row}</span>
                {item.slug && <span className="font-mono text-muted-2"> · {item.slug}</span>}
                <span className="text-status-fail"> — {item.error}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {shown > 0 && (
        <div>
          <p className="text-xs text-muted-2">
            {report.dryRun ? "Что изменится:" : "Что изменилось:"}
            {shown < total ? ` показаны первые ${shown} из ${total}.` : ""}
          </p>
          <ul className="mt-1 max-h-80 divide-y divide-border overflow-y-auto rounded-xl border border-border text-xs">
            {report.preview.map((item) => (
              <li key={`${item.row}-${item.slug}`} className="px-3 py-2">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-muted-2">Строка {item.row}</span>
                  <span className="text-foreground">
                    {item.action === "create" ? "Новая сцена-черновик: " : ""}«{item.title || item.slug}»
                  </span>
                  <span className="font-mono text-muted-2">{item.slug}</span>
                </div>
                {item.changes.length > 0 && (
                  <ul className="mt-1 space-y-0.5">
                    {item.changes.map((change) => (
                      <li key={change.field} className="break-words text-muted">
                        <span className="text-muted-2">{IMPORT_FIELDS[change.field] ?? change.field}:</span>{" "}
                        {changeText(change, index, audiences)}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
