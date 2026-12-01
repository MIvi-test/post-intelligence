import { useEffect, useRef, useState, type FormEvent } from "react";
import { request, type ModelProvider } from "./copilot-data";

const settingsPath = "/api/copilot/model-settings";
type ModelSettings = { provider: ModelProvider; endpoint: string; model: string; models: string[]; error?: string };

export function CopilotModelSettings() {
  const [allowed, setAllowed] = useState(false);
  const [settings, setSettings] = useState<ModelSettings>();
  const [provider, setProvider] = useState<ModelProvider>("ollama");
  const [endpoint, setEndpoint] = useState("");
  const [model, setModel] = useState("");
  const [operation, setOperation] = useState<"load" | "refresh" | "save" | "check">();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef<AbortController>();

  useEffect(() => {
    let mounted = true;
    void window.peiSession?.then(() => {
      if (mounted) setAllowed(window.peiCan("access.manage"));
    }).catch(() => {
      if (mounted) setAllowed(false);
    });
    return () => {
      mounted = false;
      pending.current?.abort();
    };
  }, []);

  async function update(action: "load" | "refresh" | "save" | "check") {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setOperation(action);
    setError("");
    setNotice("");
    try {
      const result = await request<Partial<ModelSettings>>(action === "check" ? `${settingsPath}/check` : settingsPath, controller.signal,
        action === "save" || action === "check" ? { provider, endpoint: endpoint.trim(), model: model.trim() } : undefined);
      if (controller.signal.aborted) return;
      if ((result.provider !== "ollama" && result.provider !== "openai")
          || typeof result.endpoint !== "string" || typeof result.model !== "string" ||
          (action !== "save" && action !== "check" && !Array.isArray(result.models))) {
        throw new Error(result.error || "Сервер вернул неполные настройки модели.");
      }
      if (action === "check") {
        setNotice("Модель доступна у провайдера. Проверка не запускает генерацию.");
        return;
      }
      setSettings({ provider: result.provider, endpoint: result.endpoint, model: result.model, models: result.models ?? [] });
      if (action !== "refresh") {
        setProvider(result.provider);
        setEndpoint(result.endpoint);
        setModel(result.model);
      }
      setError(result.error || "");
      if (action === "save" && !result.error) setNotice("Настройки сохранены.");
      if (action === "refresh" && !result.error) setNotice("Список моделей обновлён.");
    } catch (error) {
      if (!controller.signal.aborted) {
        setError(error instanceof Error ? error.message : "Не удалось получить настройки модели.");
      }
    } finally {
      if (pending.current === controller) {
        pending.current = undefined;
        setOperation(undefined);
      }
    }
  }

  function open() {
    if (!dialog.current || dialog.current.open) return;
    setSettings(undefined);
    setEndpoint("");
    setModel("");
    dialog.current.showModal();
    void update("load");
  }

  function close() {
    pending.current?.abort();
    pending.current = undefined;
    setOperation(undefined);
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (settings && endpoint.trim() && model.trim()) void update("save");
  }

  if (!allowed) return null;

  const openAi = provider === "openai";
  const endpointChanged = settings && (provider !== settings.provider || endpoint.trim() !== settings.endpoint);
  return <>
    <button className="button button-subtle" type="button" onClick={open} aria-haspopup="dialog" aria-label="Настройки модели" title="Настройки модели">
      <span aria-hidden="true">⚙</span>
    </button>
    <dialog ref={dialog} className="copilot-model-settings" aria-labelledby="copilot-model-settings-title"
      onClose={close} onCancel={(event) => { if (operation === "save") event.preventDefault(); }}>
      <header className="copilot-inline-actions copilot-model-settings-header">
        <h2 id="copilot-model-settings-title">Настройки модели</h2>
        <button className="button button-subtle" type="button" disabled={operation === "save"}
          onClick={() => dialog.current?.close()}>Закрыть</button>
      </header>
      <form onSubmit={save} aria-busy={!!operation}>
        <label className="field">Провайдер
          <select name="provider" value={provider} disabled={!settings || !!operation} onChange={(event) => {
            const next = event.target.value as ModelProvider;
            setProvider(next);
            setEndpoint(next === settings?.provider ? settings.endpoint : "");
            setModel(next === settings?.provider ? settings.model : "");
            setNotice("");
            setError("");
          }}>
            <option value="ollama">Ollama</option>
            <option value="openai">OpenAI-совместимый API</option>
          </select>
        </label>
        <label className="field">Базовый URL API
          <input type="url" name="endpoint" required placeholder={openAi ? "https://api.example.com/v1" : "http://127.0.0.1:11434"}
            value={endpoint} disabled={!settings || !!operation} onChange={(event) => {
              setEndpoint(event.target.value);
              setNotice("");
            }} />
        </label>
        {!endpointChanged && !!settings?.models.length && <label className="field">Модели на сервере
          <select value={settings.models.includes(model) ? model : ""} disabled={!!operation} onChange={(event) => {
            setModel(event.target.value);
            setNotice("");
          }}>
            <option value="" disabled>Выберите модель</option>
            {settings.models.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>}
        <label className="field">Имя модели
          <input name="model" required autoComplete="off"
            aria-describedby="copilot-model-help" value={model} disabled={!settings || !!operation} onChange={(event) => {
              setModel(event.target.value);
              setNotice("");
            }} />
        </label>
        <p id="copilot-model-help" className="copilot-muted">{openAi
          ? "Укажите базовый URL API и идентификатор модели. Ключ задаётся на сервере приложения."
          : "Имя модели должно совпадать с тегом модели в Ollama."}
          {endpointChanged && " Список для нового URL доступен после сохранения."}</p>
        <div className="copilot-inline-actions">
          <button className="button button-subtle" type="button" disabled={!!operation || !!endpointChanged}
            onClick={() => void update(settings ? "refresh" : "load")}>Обновить список моделей</button>
          <button className="button button-subtle" type="button" disabled={!settings || !!operation || !endpoint.trim() || !model.trim()}
            onClick={() => void update("check")}>Проверить модель</button>
          <button className="button button-primary" type="submit" disabled={!settings || !!operation || !endpoint.trim() || !model.trim()}>Сохранить</button>
        </div>
      </form>
      <p className="copilot-status" role="status">{operation === "load" ? "Загружаем настройки…"
        : operation === "refresh" ? "Получаем список моделей…" : operation === "save" ? "Сохраняем настройки…"
        : operation === "check" ? "Проверяем модель…" : notice}</p>
      {error && <p className="copilot-model-settings-error" role="alert">{error}</p>}
    </dialog>
  </>;
}
