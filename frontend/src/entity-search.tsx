import React, { useEffect, useId, useRef, useState } from "react";
import "./entity-search.css";

type Option = { value: string; label: string; search?: string };

type SearchableSelectProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly Option[];
  placeholder?: string;
  disabled?: boolean;
  id?: string;
};

const normalize = (text: string) => text.toLocaleLowerCase("ru").replaceAll("ё", "е");

export function SearchableSelect({
  label,
  value,
  onChange,
  options,
  placeholder = "Введите название или код",
  disabled,
  id,
}: SearchableSelectProps) {
  const generatedId = useId();
  const controlId = id ?? generatedId;
  const listId = controlId + "-options";
  const labelId = controlId + "-label";
  const valueId = controlId + "-value";
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const words = normalize(query).trim().split(/\s+/).filter(Boolean);
  const matches = words.length
    ? options.filter((option) => {
        const text = normalize(`${option.label} ${option.value} ${option.search ?? ""}`);
        return words.every((word) => text.includes(word));
      })
    : options;
  const active = matches[activeIndex];
  const activeId = active ? `${listId}-${activeIndex}` : undefined;

  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);

  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView({ block: "nearest" });
  }, [activeId]);

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  function show(last = false) {
    const selected = options.findIndex((option) => option.value === value);
    setQuery("");
    setActiveIndex(selected >= 0 ? selected : last ? options.length - 1 : 0);
    setOpen(true);
  }

  function close(returnFocus = false) {
    setOpen(false);
    if (returnFocus) trigger.current?.focus();
  }

  function choose(option: Option) {
    close(true);
    if (value !== option.value) onChange(option.value);
  }

  return (
    <div
      className="field entity-search"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) close();
      }}
    >
      <label id={labelId} htmlFor={controlId}>{label}</label>
      <button
        ref={trigger}
        id={controlId}
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-labelledby={`${labelId} ${valueId}`}
        aria-controls={open ? listId : undefined}
        disabled={disabled}
        onClick={() => open ? close() : show()}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            if (open) input.current?.focus();
            else show(event.key === "ArrowUp");
          }
          if (event.key === "Escape" && open) {
            event.preventDefault();
            close(true);
          }
        }}
      >
        <span id={valueId}>{options.find((option) => option.value === value)?.label ?? (value || "Выбрать")}</span>
        <span className="entity-search-arrow" aria-hidden="true" />
      </button>
      {open && (
        <div className="entity-search-popup">
          <input
            ref={input}
            role="combobox"
            aria-label={`Поиск · ${label}`}
            aria-autocomplete="list"
            aria-expanded="true"
            aria-controls={listId}
            aria-activedescendant={activeId}
            placeholder={placeholder}
            autoComplete="off"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={(event) => {
              switch (event.key) {
                case "ArrowDown":
                case "ArrowUp": {
                  event.preventDefault();
                  const step = event.key === "ArrowDown" ? 1 : -1;
                  setActiveIndex(Math.max(0, Math.min(matches.length - 1, activeIndex + step)));
                  break;
                }
                case "Enter":
                  event.preventDefault();
                  if (active) choose(active);
                  break;
                case "Escape":
                  event.preventDefault();
                  event.stopPropagation();
                  close(true);
                  break;
              }
            }}
          />
          <ul className="entity-search-options" id={listId} role="listbox" aria-labelledby={labelId}>
            {matches.map((option, index) => (
              <li
                key={option.value}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={option.value === value}
                data-active={index === activeIndex}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
              >
                {option.label}
              </li>
            ))}
          </ul>
          {!matches.length && <p role="status">Совпадений нет</p>}
        </div>
      )}
    </div>
  );
}
