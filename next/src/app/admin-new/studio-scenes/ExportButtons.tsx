"use client";

import { useState } from "react";
import { FiDownload } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { btn } from "../vstudio-showcase/parts";
import { exportFile, exportPath, type ExportFile, type ExportFormat } from "./catalogAdmin";
import { errorText, type Filters, type SceneSort } from "./scenesAdmin";

type Props = {
  filters: Filters;
  sort: SceneSort;
  notify: (tone: "ok" | "fail", text: string) => void;
};

/**
 * Файл — в загрузки браузера. Панель входит по токену в заголовке, а не по
 * cookie, поэтому обычная ссылка на export/ ответила бы «нет доступа»: берём
 * файл запросом и отдаём браузеру уже готовым.
 */
function saveFile(file: ExportFile) {
  const url = URL.createObjectURL(new Blob([file.text], { type: file.type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = file.name;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Сразу отпускать нельзя: часть браузеров начинает скачивание чуть позже клика.
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

const FORMATS: { key: ExportFormat; label: string; title: string }[] = [
  {
    key: "csv",
    label: "Выгрузить CSV",
    title: "Показанные сцены — для Excel и Google Таблиц (разделитель «;», рубрики кодами и названиями)",
  },
  { key: "json", label: "Выгрузить JSON", title: "Показанные сцены — для программ и обратного импорта" },
];

/** Выгрузка показанных сцен — с теми же фильтрами и порядком, что у списка. */
export default function ExportButtons({ filters, sort, notify }: Props) {
  const [busy, setBusy] = useState<ExportFormat | null>(null);

  const run = async (format: ExportFormat) => {
    if (busy) return;
    setBusy(format);
    const res = await fetchData<unknown>(exportPath(format, filters, sort), "GET", undefined, true);
    setBusy(null);
    const file = res.ok ? exportFile(format, res.data, res.headers.get("content-disposition")) : null;
    if (!file) {
      notify("fail", errorText(res, "Не удалось выгрузить сцены"));
      return;
    }
    saveFile(file);
    notify("ok", `Файл готов: ${file.name}.`);
  };

  return (
    <>
      {FORMATS.map((format) => (
        <button
          key={format.key}
          type="button"
          onClick={() => void run(format.key)}
          disabled={busy !== null}
          title={format.title}
          className={`${btn()} min-h-9`}
        >
          <FiDownload className={`h-3.5 w-3.5 ${busy === format.key ? "motion-safe:animate-pulse" : ""}`} aria-hidden />
          {busy === format.key ? "Готовлю…" : format.label}
        </button>
      ))}
    </>
  );
}
