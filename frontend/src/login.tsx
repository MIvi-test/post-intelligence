import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";

type Theme = "system" | "light" | "dark";
const roles = [
  ["employee", "Сотрудник ОПС", "ОПС 0012 · просмотр и работы"],
  ["office_manager", "Руководитель ОПС", "ОПС 0012 · импорт и карточка"],
  ["operations", "Эксплуатация", "Регион R01 · календарь работ"],
  [
    "regional_manager",
    "Региональный менеджер",
    "Регион R01 · реестр и показатели",
  ],
  ["admin", "Администратор", "Вся сеть · справочники и доступ"],
] as const;

function savedTheme(): Theme {
  try {
    const value = localStorage.getItem("pei-theme");
    if (value === "light" || value === "dark") return value;
  } catch {
    /* Storage is optional. */
  }
  return "system";
}

function Login() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [activeRole, setActiveRole] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [demoUsers, setDemoUsers] = useState(false);
  const [theme, setTheme] = useState<Theme>(savedTheme);
  const passwordInput = useRef<HTMLInputElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    void fetch("/api/session")
      .then((response) => response.ok ? response.json() : null)
      .then((session) => setDemoUsers(session?.demo_users === true))
      .catch(() => {});
  }, []);

  useEffect(() => {
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const resolved =
        theme === "system" ? (system.matches ? "dark" : "light") : theme;
      document.documentElement.dataset.theme = resolved;
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute("content", resolved === "dark" ? "#191229" : "#23183b");
    };
    apply();
    system.addEventListener("change", apply);
    return () => system.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === "pei-theme" || event.key === null)
        setTheme(savedTheme());
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) {
        let message = "Не удалось войти. Проверьте учётные данные.";
        try {
          const result: unknown = await response.json();
          if (
            typeof result === "object" &&
            result !== null &&
            "error" in result &&
            typeof result.error === "string"
          )
            message = result.error;
        } catch {
          /* Keep the fallback for non-JSON errors. */
        }
        throw new Error(message);
      }
      const passport = new URLSearchParams(window.location.search).get(
        "passport",
      );
      window.location.replace(
        passport
          ? `/passport?${new URLSearchParams({ office_id: passport })}`
          : "/",
      );
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : "Не удалось войти.",
      );
      passwordInput.current?.focus();
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-layout">
      <section className="card login-card">
        <div className="login-top">
          <div className="identity login-brand">
            <div className="identity-mark" aria-hidden="true">
              <span></span>
              <span></span>
              <span></span>
            </div>
            <div>
              <strong>Post Energy Intelligence</strong>
              <span>Управление эффективностью почтовой сети</span>
            </div>
          </div>
          <label className="theme-picker">
            Тема{" "}
            <select
              value={theme}
              onChange={(event) => {
                const value = event.target.value as Theme;
                setTheme(value);
                try {
                  localStorage.setItem("pei-theme", value);
                } catch {
                  /* Theme still applies locally. */
                }
              }}
            >
              <option value="system">Системная</option>
              <option value="light">Светлая</option>
              <option value="dark">Тёмная</option>
            </select>
          </label>
        </div>
        <h1>Вход в систему</h1>
        <p>
          {demoUsers
            ? "Выберите демонстрационную роль или введите учётные данные вручную."
            : "Введите учётные данные."}
        </p>
        <form onSubmit={login}>
          <label className="field">
            Учётная запись
            <input
              name="username"
              autoComplete="username"
              required
              list={demoUsers ? "demo-accounts" : undefined}
              placeholder={demoUsers ? "Например, office_manager" : undefined}
              value={username}
              onChange={(event) => {
                setUsername(event.target.value);
                setActiveRole("");
              }}
            />
          </label>
          {demoUsers && <datalist id="demo-accounts">
            {roles.map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </datalist>}
          <label className="field">
            Пароль
            <input
              ref={passwordInput}
              name="password"
              type="password"
              autoComplete="current-password"
              required
              placeholder="Введите пароль"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          {error && (
            <p className="login-error" role="alert">
              {error}
            </p>
          )}
          <button
            ref={submitButton}
            className="button button-primary"
            type="submit"
            disabled={busy}
          >
            Войти
          </button>
        </form>
        {demoUsers && <div
          className="demo-roles"
          aria-label="Быстрый выбор демонстрационной роли"
        >
          <p className="demo-roles-title">Быстрый выбор роли (демо)</p>
          <div className="demo-roles-grid">
            {roles.map(([id, name, description]) => (
              <button
                key={id}
                type="button"
                className="demo-role-btn"
                data-active={String(activeRole === id)}
                onClick={() => {
                  setUsername(id);
                  setPassword("pei-demo-only");
                  setActiveRole(id);
                  setError("");
                  submitButton.current?.focus();
                }}
              >
                <strong>{name}</strong>
                <span>{description}</span>
              </button>
            ))}
          </div>
          <p className="demo-hint">
            Клик по роли подставит логин и демо-пароль{" "}
            <code>pei-demo-only</code>.
          </p>
        </div>}
      </section>
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<Login />);
