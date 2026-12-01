import { type FormEvent, type ReactNode, useState } from "react";
import { type Work, localTime, messageOf, request, statusNames, workTypes } from "./operations-api";
import { type WorkDetail, WorkSavings } from "./operations-savings";

export type Mutation = <T>(path: string, payload: unknown, success: (data: T) => string, after?: () => void) => Promise<void>;
const transitions: Record<string, string[]> = {
  planned: ["assigned", "cancelled"],
  assigned: ["accepted", "rejected", "cancelled"],
  accepted: ["in_progress", "rejected", "cancelled"],
  in_progress: ["completed", "rejected", "cancelled"],
  completed: ["verified", "rejected"],
  rejected: ["assigned", "cancelled"],
};
const actionNames: Record<string, string> = {
  assigned: "Назначить", accepted: "Принять", in_progress: "Начать",
  completed: "Отметить выполнение", verified: "Подтвердить выполнение",
  rejected: "Отклонить", cancelled: "Отменить",
};

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  return <span className="operations-state" data-tone={tone}>{children}</span>;
}

function WorkTransition({ work, allowed, mutate }: { work: Work; allowed: string[]; mutate: Mutation }) {
  const [status, setStatus] = useState(allowed[0]);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const note = String(form.get("note") ?? "").trim();
    setBusy(true);
    try {
      await mutate("/api/operations/transition", {
        id: work.id, status, expected_version: work.version,
        ...(status === "assigned" && { assignee: String(form.get("assignee") ?? "").trim() }),
        ...(note && { note }),
      }, () => "Статус работы обновлён.");
    } finally {
      setBusy(false);
    }
  }

  return <details className="operations-transition">
    <summary>Изменить статус</summary>
    <form onSubmit={(event) => void submit(event)}>
      <div className="operations-form-grid">
        <label className="field">Действие<select name="status" value={status} onChange={(event) => setStatus(event.target.value)}>
          {allowed.map((key) => <option value={key} key={key}>{actionNames[key] || statusNames[key] || key}</option>)}
        </select></label>
        <label className="field" hidden={status !== "assigned"}>Исполнитель<input name="assignee" maxLength={120} defaultValue={work.assignee} required={status === "assigned"} /></label>
      </div>
      <label className="field">Комментарий<input name="note" maxLength={400} /></label>
      <div className="operations-actions">
        <button className="button button-primary" disabled={busy}>Сохранить статус</button>
      </div>
    </form>
  </details>;
}

function readPhoto(file: File) {
  if (file.size > 4 * 1024 * 1024) throw new Error("Выберите фото размером до 4 МБ.");
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Не удалось прочитать фото."));
    reader.readAsDataURL(file);
  });
}

function WorkCompletion({ work, onComplete }: { work: Work; onComplete: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const photo = form.get("photo");
    if (!(photo instanceof File) || !photo.size) return;
    setBusy(true);
    setMessage("Отправляем отчёт…");
    try {
      const photo_base64 = await readPhoto(photo);
      await request("/api/operations/complete", {
        id: work.id, expected_version: work.version, checked: form.getAll("checked"),
        note: String(form.get("note") ?? "").trim(), photo_base64,
      });
      try {
        await onComplete(work.id);
      } catch {
        setMessage("Отчёт сохранён. Обновите страницу, чтобы увидеть статус.");
      }
    } catch (error) {
      setMessage(error instanceof TypeError
        ? "Не удалось подтвердить отправку. Проверьте связь и повторите запрос."
        : messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  return <details className="operations-transition operations-completion">
    <summary>Отчёт о выполнении</summary>
    <form onSubmit={(event) => void submit(event)}>
      <fieldset className="operations-checklist">
        <legend>Чек-лист выполнения</legend>
        {work.completion_checklist?.map(({ id, label }) => <label key={id}>
          <input type="checkbox" name="checked" value={id} required /> {label}
        </label>)}
      </fieldset>
      <label className="field">Фото результата (JPEG или PNG, до 4 МБ)
        <input name="photo" type="file" accept="image/jpeg,image/png" capture="environment" required />
      </label>
      <label className="field">Комментарий<textarea name="note" maxLength={400} rows={3} required /></label>
      <button className="button button-primary" disabled={busy}>Отправить на проверку</button>
      <p className="operations-hint" role="status">{message}</p>
    </form>
  </details>;
}

function WorkDetails({ id, title, loading, children }: {
  id: string;
  title: string;
  loading: string;
  children: (detail: WorkDetail) => ReactNode;
}) {
  const [detail, setDetail] = useState<WorkDetail>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    if (detail || busy) return;
    setBusy(true);
    setMessage(loading);
    try {
      setDetail(await request<WorkDetail>(`/api/operations/${encodeURIComponent(id)}`));
      setMessage("");
    } catch (error) {
      setMessage(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  return <details className="operations-transition" onToggle={(event) => {
    if (event.currentTarget.open) void load();
  }}>
    <summary>{title}</summary>
    <div className="operations-history">{detail ? children(detail) : <p className="operations-hint" role="status">{message}</p>}</div>
  </details>;
}

export function WorkCard({ work, zone, mutate, onComplete, labels = workTypes }: {
  labels?: Record<string, string>;
  work: Work;
  zone: string;
  mutate: Mutation;
  onComplete: (id: string) => Promise<void>;
}) {
  const allowed = work.allowed_transitions || transitions[work.status] || [];
  const start = localTime(work.planned_at, zone);
  const due = localTime(work.due_at, zone, true);

  return <article className="operations-work" id={`work-${work.id}`} tabIndex={-1}>
    <div className="operations-work-content">
      <h4 className="operations-summary">{work.title}</h4>
      <p className="operations-hint">{[labels[work.work_type] || work.work_type, start, due && `Срок: ${due}`, work.assignee].filter(Boolean).join(" · ")}</p>
      {work.description && <p className="operations-work-description">{work.description}</p>}
    </div>
    <div className="operations-work-states">
      <Badge tone={work.status === "verified" ? "done" : undefined}>{statusNames[work.status] || work.status}</Badge>
      {work.overdue ? <Badge tone="late">Просрочено</Badge> : work.due_soon && <Badge tone="soon">Срок в течение суток</Badge>}
    </div>
    <div className="operations-work-actions">
      {!!work.completion_checklist?.length && <WorkCompletion work={work} onComplete={onComplete} />}
      {!!allowed.length && <WorkTransition work={work} allowed={allowed} mutate={mutate} />}
      <WorkDetails id={work.id} title="История работы" loading="Загружаем историю…">
        {({ history }) => <ol className="operations-events">{history.map((event, index) =>
          <li key={index}>{statusNames[event.status] || event.status} · {localTime(event.recorded_at, zone, true)} · {event.actor}
            {event.note && <p className="operations-hint">{event.note}</p>}
            {event.completion && <div className="operations-completion-evidence">
              <ul className="operations-events">{event.completion.checklist.map(({ id, label }) => <li key={id}>{label}</li>)}</ul>
              <a className="button button-subtle" href={event.completion.photo_url} target="_blank" rel="noopener">Открыть фото результата</a>
            </div>}
          </li>)}</ol>}
      </WorkDetails>
      {work.status === "verified" && <WorkDetails id={work.id} title="Подтверждение экономии" loading="Загружаем оценку…">
        {(detail) => <WorkSavings work={work} detail={detail} zone={zone} />}
      </WorkDetails>}
    </div>
  </article>;
}
