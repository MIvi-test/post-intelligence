import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";

type Passport = {
  office: {
    id: string;
    name: string;
    code: string;
    address_label: string;
    schedule: string;
    timezone: string;
    responsible_role: string;
    responsible_name?: string;
    responsible_login?: string;
  };
  works: {
    id: string;
    title: string;
    status: string;
    planned_day: string;
    due_at: string;
  }[];
  open_work_count: number;
};
const statuses: Record<string, string> = {
  planned: "Запланирована",
  assigned: "Назначена",
  accepted: "Принята",
  in_progress: "В работе",
  rejected: "Требует повторного назначения",
};

function PassportPage() {
  const officeId = new URLSearchParams(location.search).get("office_id");
  const [passport, setPassport] = useState<Passport | null>(null);
  const [message, setMessage] = useState(
    officeId
      ? "Загрузка паспорта…"
      : "Откройте паспорт нужного отделения из реестра.",
  );
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem("pei-theme") || "system";
    } catch {
      return "system";
    }
  });

  useEffect(() => {
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (system.matches ? "dark" : "light") : theme;
    };
    apply();
    system.addEventListener("change", apply);
    return () => system.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    if (!officeId) return;
    const controller = new AbortController();
    async function load(id: string) {
      try {
        const response = await fetch(
          `/api/office-passport?${new URLSearchParams({ office_id: id })}`,
          { signal: controller.signal },
        );
        const payload: unknown = await response.json();
        if (!response.ok) {
          const text =
            typeof payload === "object" &&
            payload !== null &&
            "error" in payload &&
            typeof payload.error === "string"
              ? payload.error
              : "Не удалось загрузить паспорт.";
          throw new Error(text);
        }
        setPassport(payload as Passport);
        setMessage("");
      } catch (error) {
        if (!controller.signal.aborted)
          setMessage(
            error instanceof Error
              ? error.message
              : "Не удалось загрузить паспорт.",
          );
      }
    }
    void load(officeId);
    return () => controller.abort();
  }, [officeId]);

  const office = passport?.office;
  const qr = `/api/office-passport/qr?${new URLSearchParams({ office_id: officeId || "" })}`;
  const fields = office && [
    ["Код ОПС", office.code],
    ["Адрес", office.address_label],
    ["График", office.schedule],
    ["Часовой пояс", office.timezone],
    ["Ответственный", [office.responsible_name, office.responsible_login, office.responsible_role].filter(Boolean).join(" · ")],
  ];
  function due(value: string): string {
    try {
      return new Intl.DateTimeFormat("ru-RU", {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone: office?.timezone,
      }).format(new Date(value));
    } catch {
      return value;
    }
  }
  return (
    <main id="main" className="office-energy-main content">
      <header className="topbar">
        <a
          href={
            office
              ? `/registry?${new URLSearchParams({ id: office.id })}`
              : "/registry"
          }
        >
          Реестр ОПС
        </a>
        <label className="theme-picker">
          Тема{" "}
          <select
            value={theme}
            onChange={(event) => {
              const value = event.target.value;
              setTheme(value);
              try {
                localStorage.setItem("pei-theme", value);
              } catch {
                /* Storage is optional. */
              }
            }}
          >
            <option value="system">Системная</option>
            <option value="light">Светлая</option>
            <option value="dark">Тёмная</option>
          </select>
        </label>
      </header>
      <h1>{office?.name || "QR-паспорт ОПС"}</h1>
      <p role="status">{message}</p>
      {passport && office && (
        <>
          <section className="card registry-card">
            <h2>Сведения об отделении</h2>
            <dl>
              {fields &&
                fields.map(([label, value]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd>{value || "—"}</dd>
                  </div>
                ))}
            </dl>
          </section>
          <section className="card registry-card">
            <h2>Открытые работы ({passport.open_work_count})</h2>
            <ul>
              {passport.works.length ? (
                passport.works.map((work) => (
                  <li key={work.id}>
                    <a
                      href={`/operations?${new URLSearchParams({ office_id: office.id, work_id: work.id, planned_day: work.planned_day })}`}
                    >
                      {work.title}
                    </a>{" "}
                    · {statuses[work.status] || work.status} · срок{" "}
                    {due(work.due_at)}
                  </li>
                ))
              ) : (
                <li>Открытых работ нет.</li>
              )}
            </ul>
          </section>
          <section className="card registry-card">
            <h2>QR-код для быстрого доступа</h2>
            <img
              src={qr}
              alt="QR-код этой карточки ОПС"
              width="210"
              height="210"
            />
            <p>
              <a
                className="button button-subtle"
                href={qr}
                download="passport-qr.png"
              >
                Скачать PNG
              </a>
            </p>
          </section>
        </>
      )}
    </main>
  );
}

const root = document.getElementById("root");
if (root) flushSync(() => createRoot(root).render(<PassportPage />));
