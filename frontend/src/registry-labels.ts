import { useEffect, useState } from "react";

type Labels = Record<string, string>;
type Dictionary = { key: string; options: Labels; option_order?: string[] };

export function useRegistryLabels(key: string, defaults: Labels): Labels {
  const [dictionary, setDictionary] = useState<Dictionary>();
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch("/api/registry-configuration", { signal: controller.signal });
        if (!response.ok) return;
        const { dictionaries } = await response.json() as { dictionaries: Dictionary[] };
        if (!controller.signal.aborted) setDictionary(dictionaries.find((entry) => entry.key === key));
      } catch {
        // Keep the built-in labels if the configuration is unavailable.
      }
    }
    void load();
    return () => controller.abort();
  }, [key]);
  if (dictionary?.key !== key) return defaults;
  return Object.fromEntries([
    ...(dictionary.option_order ?? Object.keys(dictionary.options)).map((code) => [code, dictionary.options[code]]),
    ...Object.entries(defaults).filter(([code]) => !Object.hasOwn(dictionary.options, code)),
  ]);
}
