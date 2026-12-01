import type { ReactNode } from "react";

export function DispatchLayout({ title, description, lab, children }: {
  title: string; description: string; lab?: boolean; children: ReactNode;
}) {
  const activeSection = location.pathname === "/navigation" ? "navigation" : "incidents";
  return <>
    <a className="skip-link" href="#main">К основному содержанию</a>
    <aside className="rail">
      <div className="identity">
        <div className="identity-mark" aria-hidden="true"><span /><span /><span /></div>
        <div><strong>Post Energy Intelligence</strong><span>Управление эффективностью почтовой сети</span></div>
      </div>
      <nav className="rail-nav" aria-label="Разделы">
        <a href="/">Обзор</a>
        <a href="/registry">Реестр ОПС</a>
        <a href="/operations">Календарь работ</a>
        <a href="/simulation">Симуляция</a>
        <a href="/incidents" className={activeSection === "incidents" ? "rail-current" : undefined}>Инциденты</a>
        <a href="/navigation" className={activeSection === "navigation" ? "rail-current" : undefined}>Маршрут бригады</a>
      </nav>
    </aside>
    <main id="main">
      <header className="topbar">
        <div className="topbar-location">
          {lab && <><a href="/simulation">Лаборатория</a><span aria-hidden="true">/</span></>}
          <strong>{title}</strong>
        </div>
        <label className="theme-picker">Тема<select data-theme-picker>
          <option value="system">Системная</option><option value="light">Светлая</option><option value="dark">Тёмная</option>
        </select></label>
      </header>
      <div className="content">
        <section className="page-header">
          <div><h1>{title}</h1><p>{description}</p></div>
          {lab && <span className="source-pill"><span aria-hidden="true" />Синтетические данные</span>}
        </section>
        {children}
      </div>
    </main>
  </>;
}
