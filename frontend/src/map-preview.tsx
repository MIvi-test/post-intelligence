import { Component, lazy, Suspense, useEffect, useState, type ComponentProps, type ReactNode } from "react";
import type { GeographicOffice } from "./geographic-map";

const Map = lazy(() => import("./geographic-map").then(({ GeographicMap }) => ({ default: GeographicMap })));

class MapLoadBoundary extends Component<{ children: ReactNode; onUnavailable?: (reason: string) => void }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onUnavailable?.("Не удалось загрузить модуль карты. Обновите страницу и повторите попытку.");
  }

  render() {
    return this.state.failed
      ? <p role="status">Не удалось загрузить модуль карты. Обновите страницу и повторите попытку.</p>
      : this.props.children;
  }
}

export function LoadableGeographicMap(props: ComponentProps<typeof Map>) {
  return <MapLoadBoundary onUnavailable={props.onUnavailable}>
    <Suspense fallback={<p role="status">Загружаем локальную карту…</p>}>
      <Map {...props} />
    </Suspense>
  </MapLoadBoundary>;
}

type Office = Partial<Pick<GeographicOffice, "address_label">> & {
  id: string;
  name: string;
  lat?: number | null;
  lon?: number | null;
  dataset_id?: string | null;
};

export function OfficeMapPreview({ officeId, office }: { officeId: string; office?: Office }) {
  const [visible, setVisible] = useState(false);
  const [result, setResult] = useState<{ id: string; office?: Office; error?: string }>();
  useEffect(() => {
    if (office || !visible) return;
    const request = new AbortController();
    void fetch(`/api/registry/${encodeURIComponent(officeId)}`, { signal: request.signal })
      .then(async (response) => {
        const result = await response.json().catch(() => null);
        if (!response.ok || !result?.office) throw new Error(result?.error || "Карточка отделения недоступна.");
        if (!request.signal.aborted) setResult({ id: officeId, office: result.office });
      })
      .catch((cause) => { if (!request.signal.aborted) setResult({ id: officeId, error: (cause as Error).message }); });
    return () => request.abort();
  }, [office, officeId, visible]);

  const loaded = result?.id === officeId ? result : undefined;
  const preview = office ?? loaded?.office;
  const url = `/infrastructure-map?${new URLSearchParams({ office_id: officeId, scope: preview?.dataset_id ? "archive" : "registry" })}`;
  return <details onToggle={(event) => setVisible(event.currentTarget.open)}>
    <summary>Расположение отделения</summary>
    {!visible ? null : !office && loaded?.error ? <p role="status">{loaded.error}</p> : !preview ? <p role="status">Загружаем отделение…</p>
      : preview.lat == null || preview.lon == null ? <p>У отделения нет координат.</p> : <>
        {preview.dataset_id && <p>Модельные координаты демоархива.</p>}
        <LoadableGeographicMap
          offices={[{ ...preview, lat: Number(preview.lat), lon: Number(preview.lon) }]}
          modelCoordinates={Boolean(preview.dataset_id)}
        />
        <p><a href={url}>Открыть карту инфраструктуры</a></p>
      </>}
  </details>;
}
