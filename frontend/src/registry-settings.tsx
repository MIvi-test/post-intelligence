import { type FormEvent, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type FieldType = "text" | "number" | "date" | "boolean" | "dictionary";
type Definition = { key: string; label: string; version: number };
type Dictionary = Definition & { options: Record<string, string> };
type Field = Definition & {
  type: FieldType;
  dictionary?: string | null;
  required: boolean;
  archived: boolean;
  default: string | number | boolean | null;
};
type Configuration = { dictionaries: Dictionary[]; fields: Field[] };
type DictionaryDraft = { key: string; label: string; options: string };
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
    options: Object.entries(row?.options ?? {})
      .map(([key, label]) => `${key} = ${label}`)
      .join("\n"),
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

function parseOptions(input: string) {
  const entries = input
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      const separator = line.indexOf("=");
      if (separator < 1)
        throw new Error("Укажите каждое значение в формате ключ = название.");
      return [
        line.slice(0, separator).trim(),
        line.slice(separator + 1).trim(),
      ];
    });
  if (new Set(entries.map(([key]) => key)).size !== entries.length) {
    throw new Error("Ключи значений должны быть уникальны.");
  }
  return Object.fromEntries(entries);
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
              options: parseOptions(dictionary.options),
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
                  placeholder="Например, building_types"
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
                  placeholder="Например, Тип здания"
                  value={dictionary.label}
                  onChange={(event) =>
                    setDictionary({ ...dictionary, label: event.target.value })
                  }
                  maxLength={120}
                  required
                  placeholder="Например, Группы отделений"
                />
              </label>
              <label className="field">
                Значения, по одному на строку
                <textarea
                  value={dictionary.options}
                  onChange={(event) =>
                    setDictionary({
                      ...dictionary,
                      options: event.target.value,
                    })
                  }
                  rows={4}
                  required
                  placeholder={"urban = Городские отделения\nrural = Сельские отделения"}
                />
                <small>Формат строки: латинский ключ = название для пользователя.</small>
              </label>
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
                  placeholder="Например, floor_count"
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
                  placeholder="Например, Количество этажей"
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
