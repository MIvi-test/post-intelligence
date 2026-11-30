import React, { useEffect, useId, useRef, useState } from "react";
import "./entity-search.css";

type Option = { value: string; label: string; search?: string };

type SearchableSelectProps = {
  label: string;
  options: readonly Option[];
  placeholder?: string;
  disabled?: boolean;
  id?: string;
} & (
  | { multiple?: false; value: string; onChange: (value: string) => void }
  | { multiple: true; value: readonly string[]; onChange: (value: string[]) => void }
);

const normalize = (text: string) => text.toLocaleLowerCase("ru").replaceAll("ё", "е");

export function SearchableSelect(props: SearchableSelectProps) {
  const { label, options, placeholder = "Введите название или код", disabled, id } = props;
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
  const isSelected = (value: string) => props.multiple
    ? value ? props.value.includes(value) : props.value.length === 0
    : props.value === value;
  const selectedLabel = props.multiple
    ? props.value.length > 1 ? `Выбрано: ${props.value.length}` : options.find((option) => isSelected(option.value))?.label
    : options.find((option) => isSelected(option.value))?.label ?? props.value;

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
    const selected = options.findIndex((option) => isSelected(option.value));
    setQuery("");
    setActiveIndex(selected >= 0 ? selected : last ? options.length - 1 : 0);
    setOpen(true);
  }

  function close(returnFocus = false) {
    setOpen(false);
    if (returnFocus) trigger.current?.focus();
  }

  function choose(option: Option) {
    if (props.multiple) {
      const { value } = option;
      props.onChange(!value ? [] : isSelected(value)
        ? props.value.filter((selected) => selected !== value)
        : [...props.value, value]);
    } else {
      close(true);
      if (props.value !== option.value) props.onChange(option.value);
    }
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
        <span id={valueId}>{selectedLabel || "Выбрать"}</span>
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
          <ul className="entity-search-options" id={listId} role="listbox" aria-labelledby={labelId} aria-multiselectable={props.multiple || undefined}>
            {matches.map((option, index) => (
              <li
                key={option.value}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={isSelected(option.value)}
                data-active={index === activeIndex}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
              >
                {props.multiple && <span className="entity-search-check" aria-hidden="true">{isSelected(option.value) ? "✓" : ""}</span>}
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
