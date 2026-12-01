import { type FormEvent, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type FieldType = "text" | "number" | "date" | "boolean" | "dictionary";
type Definition = { key: string; label: string; version: number };
type Dictionary = Definition & { options: Record<string, string>; option_order?: string[] };
type Field = Definition & {
  type: FieldType;
  dictionary?: string | null;
  required: boolean;
  archived: boolean;
  default: string | number | boolean | null;
};
type Configuration = { dictionaries: Dictionary[]; fields: Field[] };
type OptionDraft = { key: string; label: string; published: boolean };
type DictionaryDraft = { key: string; label: string; options: OptionDraft[] };
type FieldDraft = {
  key: string;
  label: string;
  type: FieldType;
  dictionary: string;
  required: boolean;
  archived: boolean;
  defaultValue: string;
};
const fieldTypes: Record<FieldType, string> = {
  text: "Текст",
  number: "Число",
  date: "Дата",
  boolean: "Да / нет",
  dictionary: "Справочник",
};

function dictionaryDraft(row?: Dictionary): DictionaryDraft {
  return {
    key: row?.key ?? "",
    label: row?.label ?? "",
    options: row ? (row.option_order ?? Object.keys(row.options)).map((key) => ({ key, label: row.options[key], published: true })) : [{ key: "", label: "", published: false }],
  };
}

function fieldDraft(row?: Field): FieldDraft {
  return {
    key: row?.key ?? "",
    label: row?.label ?? "",
    type: row?.type ?? "text",
    dictionary: row?.dictionary ?? "",
    required: Boolean(row?.required),
    archived: Boolean(row?.archived),
    defaultValue: String(row?.default ?? ""),
  };
}

function parseOptions(options: OptionDraft[]) {
  const entries = options.map(({ key, label }) => [key.trim(), label.trim()]);
  if (!entries.length || entries.some(([key, label]) => !key || !label)) {
    throw new Error("Укажите код и название каждого значения.");
  }
  if (new Set(entries.map(([key]) => key)).size !== entries.length) {
    throw new Error("Коды значений должны быть уникальны.");
  }
  return { options: Object.fromEntries(entries), option_order: entries.map(([key]) => key) };
}

async function request(
  kind?: "field" | "dictionary",
  body?: Record<string, unknown>,
): Promise<Configuration> {
  const path = "/api/registry-configuration";
  const response = await (kind
    ? fetch(`${path}/${kind}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
    : fetch(path));
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function Settings() {
  const [configuration, setConfiguration] = useState<Configuration>();
  const [dictionary, setDictionary] = useState(dictionaryDraft());
  const [field, setField] = useState(fieldDraft());
  const [selectedDictionary, setSelectedDictionary] = useState("");
  const [selectedField, setSelectedField] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState({
    text: "Загрузка настроек…",
    tone: "",
  });

  useEffect(() => {
    async function load() {
      try {
        await window.peiSession;
        if (!window.peiCan("registry.configure")) {
          setMessage({
            text: "Настройки доступны пользователям с правом изменения конфигурации реестра.",
            tone: "",
          });
          return;
        }
        setConfiguration(await request());
        setMessage({ text: "", tone: "" });
      } catch (error) {
        setMessage({ text: (error as Error).message, tone: "error" });
      }
    }
    void load();
  }, []);

  function selectDictionary(key: string, config: Configuration) {
    setSelectedDictionary(key);
    setDictionary(
      dictionaryDraft(config.dictionaries.find((row) => row.key === key)),
    );
  }

  function selectField(key: string, config: Configuration) {
    setSelectedField(key);
    setField(fieldDraft(config.fields.find((row) => row.key === key)));
  }

  async function save(
    event: FormEvent<HTMLFormElement>,
    kind: "dictionary" | "field",
  ) {
    event.preventDefault();
    if (busy || !configuration) return;
    setBusy(true);
    setMessage({ text: "", tone: "" });
    try {
      const draft = kind === "dictionary" ? dictionary : field;
      const existing =
        kind === "dictionary"
          ? configuration.dictionaries.find(
              (row) => row.key === selectedDictionary,
            )
          : configuration.fields.find((row) => row.key === selectedField);
      const payload = {
        key: draft.key,
        label: draft.label,
        expected_version: existing?.version ?? 0,
      };
      const config = await request(
        kind,
        kind === "dictionary"
          ? {
              ...payload,
              ...parseOptions(dictionary.options),
            }
          : {
              ...payload,
              type: field.type,
              dictionary: field.dictionary,
              required: field.required,
              archived: field.archived,
              default:
                field.defaultValue === ""
                  ? null
                  : field.type === "boolean"
                    ? field.defaultValue === "true"
                    : field.defaultValue,
            },
      );
      setConfiguration(config);
      selectDictionary(kind === "dictionary" ? draft.key : "", config);
      selectField(kind === "field" ? draft.key : "", config);
      setMessage({ text: "Настройка сохранена.", tone: "success" });
    } catch (error) {
      setMessage({ text: (error as Error).message, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  const isDictionaryField = field.type === "dictionary";
  const defaultOptions = isDictionaryField
    ? (configuration?.dictionaries.find((row) => row.key === field.dictionary)
        ?.options ?? {})
    : { true: "Да", false: "Нет" };
  return (
    <>
      <section className="page-header">
        <h1>Настройка полей и справочников</h1>
        <a className="button button-subtle" href="/registry">
          К реестру ОПС
        </a>
      </section>
      <p
        className="registry-message"
        role="status"
        data-tone={message.tone}
        hidden={!message.text}
      >
        {message.text}
      </p>
      {configuration && (
        <section className="card registry-configuration">
          <div className="registry-edit-grid">
            <form
              id="dictionary-form"
              onSubmit={(event) => void save(event, "dictionary")}
            >
              <h2>Справочники</h2>
              <p>Для списка групп в карточке ОПС создайте справочник с ключом <code>office_groups</code>.</p>
              <label className="field">
                Настройка
                <select
                  value={selectedDictionary}
                  onChange={(event) =>
                    selectDictionary(event.target.value, configuration)
                  }
                >
                  <option value="">Новый справочник</option>
                  {configuration.dictionaries.map((row) => (
                    <option key={row.key} value={row.key}>
                      {row.label} · {row.key}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                Ключ
                <input
                  value={dictionary.key}
                  onChange={(event) =>
                    setDictionary({ ...dictionary, key: event.target.value })
                  }
                  readOnly={Boolean(selectedDictionary)}
                  required
                  pattern="[a-z][a-z0-9_]{0,39}"
                  placeholder="Например, office_groups"
                />
              </label>
              <label className="field">
                Название
                <input
                  value={dictionary.label}
                  onChange={(event) =>
                    setDictionary({ ...dictionary, label: event.target.value })
                  }
                  maxLength={120}
                  required
                  placeholder="Например, Группы отделений"
                />
              </label>
              <fieldset className="dictionary-options">
                <legend>Значения справочника</legend>
                <p><small>Например: urban — Городские отделения, rural — Сельские отделения. При сохранении обновляется порядок строк. Опубликованные коды сохраняются.</small></p>
                {dictionary.options.map((option, index) => (
                  <div className="dictionary-option" key={index}>
                    <label className="field">
                      Код
                      <input value={option.key} readOnly={option.published} required
                        pattern="[a-z][a-z0-9_]{0,39}" placeholder="urban"
                        onChange={(event) => setDictionary({ ...dictionary, options: dictionary.options.map((row, i) => i === index ? { ...row, key: event.target.value } : row) })} />
                    </label>
                    <label className="field">
                      Название
                      <input value={option.label} required maxLength={120} placeholder="Городские отделения"
                        onChange={(event) => setDictionary({ ...dictionary, options: dictionary.options.map((row, i) => i === index ? { ...row, label: event.target.value } : row) })} />
                    </label>
                    <div className="dictionary-option-actions">
                      <button type="button" className="button button-subtle" disabled={index === 0} aria-label={`Переместить значение ${index + 1} вверх`}
                        onClick={() => setDictionary({ ...dictionary, options: dictionary.options.map((row, i, rows) => i === index - 1 ? rows[index] : i === index ? rows[index - 1] : row) })}>↑</button>
                      <button type="button" className="button button-subtle" disabled={index === dictionary.options.length - 1} aria-label={`Переместить значение ${index + 1} вниз`}
                        onClick={() => setDictionary({ ...dictionary, options: dictionary.options.map((row, i, rows) => i === index + 1 ? rows[index] : i === index ? rows[index + 1] : row) })}>↓</button>
                      <button type="button" className="button button-subtle" disabled={option.published} title={option.published ? "Опубликованные значения нельзя удалить" : "Удалить значение"} aria-label={`Удалить значение ${index + 1}`}
                        onClick={() => setDictionary({ ...dictionary, options: dictionary.options.filter((_, i) => i !== index) })}>Удалить</button>
                    </div>
                  </div>
                ))}
                <button type="button" className="button button-subtle" disabled={dictionary.options.length >= 100}
                  onClick={() => setDictionary({ ...dictionary, options: [...dictionary.options, { key: "", label: "", published: false }] })}>Добавить значение</button>
              </fieldset>
              <button className="button button-subtle" disabled={busy}>
                Сохранить справочник
              </button>
            </form>
            <form
              id="field-form"
              onSubmit={(event) => void save(event, "field")}
            >
              <h2>Дополнительные поля</h2>
              <label className="field">
                Настройка
                <select
                  value={selectedField}
                  onChange={(event) =>
                    selectField(event.target.value, configuration)
                  }
                >
                  <option value="">Новое поле</option>
                  {configuration.fields.map((row) => (
                    <option key={row.key} value={row.key}>
                      {row.label} · {row.key}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                Ключ
                <input
                  value={field.key}
                  onChange={(event) =>
                    setField({ ...field, key: event.target.value })
                  }
                  readOnly={Boolean(selectedField)}
                  required
                  pattern="[a-z][a-z0-9_]{0,39}"
                  placeholder="Например, building_area"
                />
              </label>
              <label className="field">
                Название
                <input
                  value={field.label}
                  onChange={(event) =>
                    setField({ ...field, label: event.target.value })
                  }
                  maxLength={120}
                  required
                  placeholder="Например, Площадь здания"
                />
              </label>
              <label className="field">
                Тип
                <select
                  value={field.type}
                  onChange={(event) =>
                    setField({
                      ...field,
                      type: event.target.value as FieldType,
                      defaultValue: "",
                    })
                  }
                  disabled={Boolean(selectedField)}
                >
                  {Object.entries(fieldTypes).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              {isDictionaryField && (
                <label className="field">
                  Справочник
                  <select
                    value={field.dictionary}
                    onChange={(event) =>
                      setField({
                        ...field,
                        dictionary: event.target.value,
                        defaultValue: "",
                      })
                    }
                    disabled={Boolean(selectedField)}
                    required
                  >
                    <option value="">Выберите справочник</option>
                    {configuration.dictionaries.map((row) => (
                      <option key={row.key} value={row.key}>
                        {row.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <label className="field">
                По умолчанию
                {isDictionaryField || field.type === "boolean" ? (
                  <select
                    value={field.defaultValue}
                    onChange={(event) =>
                      setField({ ...field, defaultValue: event.target.value })
                    }
                  >
                    <option value="">—</option>
                    {Object.entries(defaultOptions).map(([key, label]) => (
                      <option key={key} value={key}>
                        {label}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type={field.type}
                    value={field.defaultValue}
                    onChange={(event) =>
                      setField({ ...field, defaultValue: event.target.value })
                    }
                    step={field.type === "number" ? "any" : undefined}
                    maxLength={field.type === "text" ? 500 : undefined}
                  />
                )}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={field.required}
                  onChange={(event) =>
                    setField({ ...field, required: event.target.checked })
                  }
                />{" "}
                Обязательное
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={field.archived}
                  onChange={(event) =>
                    setField({ ...field, archived: event.target.checked })
                  }
                />{" "}
                В архиве
              </label>
              <div>
                <button className="button button-subtle" disabled={busy}>
                  Сохранить поле
                </button>
              </div>
            </form>
          </div>
        </section>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Settings />);
