import { useState, type ChangeEvent } from "react";
import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../features/auth/AuthContext";
import { useI18n } from "../i18n/I18nContext";

export function ShellLayout() {
  const { t, locale, setLocale } = useI18n();
  const { session, switchTenant, logout } = useAuth();
  const [switching, setSwitching] = useState(false);

  const handleTenantChange = async (event: ChangeEvent<HTMLSelectElement>) => {
    const nextId = event.target.value;
    if (!nextId || nextId === session?.active_tenant.tenant_id) return;
    setSwitching(true);
    try {
      await switchTenant(nextId);
    } finally {
      setSwitching(false);
    }
  };

  return (
    <div>
      <a href="#main-content">{t("common.skipToContent")}</a>
      <header>
        <p>{t("common.appName")}</p>
        <nav aria-label={t("common.primaryNavLabel")}>
          <ul>
            <li>
              <NavLink to="/create">{t("common.navCreate")}</NavLink>
            </li>
            <li>
              <NavLink to="/projects">{t("common.navProjects")}</NavLink>
            </li>
            <li>
              <NavLink to="/products">{t("common.navProducts")}</NavLink>
            </li>
            <li>
              <NavLink to="/assets">{t("common.navAssets")}</NavLink>
            </li>
            <li>
              <NavLink to="/billing">{t("common.navBilling")}</NavLink>
            </li>
          </ul>
        </nav>
        <section aria-label={t("common.accountMenuLabel")}>
          {session ? (
            <>
              <span>{session.display_name}</span>{" "}
              <label htmlFor="tenant-switcher">{t("common.switchTenantLabel")}</label>{" "}
              <select
                id="tenant-switcher"
                value={session.active_tenant.tenant_id}
                disabled={switching}
                onChange={(event) => {
                  void handleTenantChange(event);
                }}
              >
                {session.tenants.map((tenant) => (
                  <option key={tenant.tenant_id} value={tenant.tenant_id}>
                    {tenant.name}
                  </option>
                ))}
              </select>{" "}
              <span data-testid="active-tenant-name">{session.active_tenant.name}</span>{" "}
            </>
          ) : null}
          <button
            type="button"
            onClick={() => setLocale(locale === "zh-CN" ? "en-US" : "zh-CN")}
          >
            {locale === "zh-CN" ? t("common.localeEn") : t("common.localeZh")}
          </button>{" "}
          <button
            type="button"
            onClick={() => {
              void logout(false);
            }}
          >
            {t("auth.logoutButton")}
          </button>
        </section>
      </header>
      <main id="main-content">
        <Outlet />
      </main>
    </div>
  );
}
