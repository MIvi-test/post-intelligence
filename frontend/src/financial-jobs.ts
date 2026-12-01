async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.error || "Не удалось загрузить финансовый отчёт.");
  if (!data) throw new Error("Сервер вернул пустой финансовый отчёт.");
  return data;
}

type Job<T> =
  | { status: "queued" | "running" | "failed" }
  | { status: "succeeded"; report: T };

export async function fetchFinancialJob<T>(body: BodyInit, signal: AbortSignal, progress?: (message: string) => void) {
  const { job_id } = await json<{ job_id: string }>("/api/financial/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    signal,
  });
  const url = "/api/financial/jobs?" + new URLSearchParams({ job_id });
  for (;;) {
    signal.throwIfAborted();
    const job = await json<Job<T>>(url, { signal });
    if (job.status === "succeeded") return job.report;
    if (job.status === "failed") throw new Error("Финансовый расчёт завершился ошибкой. Повторите запрос.");
    progress?.(job.status === "queued" ? "Расчёт в очереди…" : "Рассчитываем финансовые показатели…");
    await new Promise(resolve => setTimeout(resolve, 1200));
  }
}
