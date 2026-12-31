import {
  Clapperboard,
  FolderOpen,
  Globe,
  Images,
  LogOut,
  Package,
  Sparkles,
  UserRound,
  Wallet,
} from "lucide-react";
import {
  Suspense,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { Link, Outlet, useLocation } from "react-router-dom";

import { SecondaryButton } from "../components/ui/Button";
import { CustomSelect } from "../components/ui/CustomSelect";
import { GlobalTaskBar } from "../components/ui/GlobalTaskBar";
import { SidebarRail, type NavItemSpec } from "../components/ui/SidebarRail";
import { SkeletonCard } from "../components/ui/SkeletonCard";
import { StatusBadge } from "../components/ui/StatusBadge";
import { TopbarNarrow } from "../components/ui/TopbarNarrow";
import { useAuth } from "../features/auth/useAuth";
import { useI18n } from "../i18n/useI18n";
import { ErrorBoundary } from "./ErrorBoundary";
import { filterVisibleGlobalTasks } from "./globalTaskFilter";
import { useNavigationProgress } from "./navigationProgress";
import { OfflineBanner } from "./OfflineBanner";
import { useEmbed } from "./useEmbed";
import { useGlobalTasks } from "./useGlobalTasks";

function useIsWideViewport(): boolean {
  const [isWide, setIsWide] = useState<boolean>(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return true;
    }
    return window.matchMedia("(min-width: 1200px)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mql = window.matchMedia("(min-width: 1200px)");
    const onChange = (event: MediaQueryListEvent) => setIsWide(event.matches);
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, []);

  return isWide;
}

function initialsFromName(name: string | undefined): string {
  const clean = (name ?? "").trim();
  if (!clean) return "U";
  return clean.slice(0, 2).toUpperCase();
}

export function ShellLayout() {
  const { t, locale, setLocale } = useI18n();
  const { session, switchTenant, logout } = useAuth();
  const { isEmbedded } = useEmbed();
  const { tasks, dismissTask } = useGlobalTasks();
  const { pathname } = useLocation();
  const isNavigating = useNavigationProgress();
  const isWide = useIsWideViewport();

  const [switching, setSwitching] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [taskBarCollapsed, setTaskBarCollapsed] = useState(true);
  const avatarRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const visibleTasks = useMemo(
    () => filterVisibleGlobalTasks(tasks, pathname),
    [tasks, pathname],
  );

  const navItems = useMemo<NavItemSpec[]>(
    () => [
      { to: "/create", label: t("common.navCreate"), fullLabel: t("common.navCreateFull"), icon: Sparkles },
      { to: "/projects", label: t("common.navProjects"), fullLabel: t("common.navProjectsFull"), icon: Clapperboard },
      { to: "/products", label: t("common.navProducts"), fullLabel: t("common.navProductsFull"), icon: Package },
      { to: "/assets", label: t("common.navAssets"), fullLabel: t("common.navAssetsFull"), icon: Images },
      { to: "/billing", label: t("common.navBilling"), fullLabel: t("common.navBillingFull"), icon: Wallet },
    ],
    [t],
  );

  const tenantOptions = useMemo(
    () =>
      (session?.tenants ?? []).map((tenant) => ({
        value: tenant.tenant_id,
        label: tenant.name,
      })),
    [session],
  );

  const handleTenantChange = async (nextId: string) => {
    if (!nextId || nextId === session?.active_tenant.tenant_id) return;
    setSwitching(true);
    try {
      await switchTenant(nextId);
    } finally {
      setSwitching(false);
    }
  };

  useLayoutEffect(() => {
    if (!menuOpen || !avatarRef.current || !menuRef.current) return;
    const anchor = avatarRef.current.getBoundingClientRect();
    const pop = menuRef.current.getBoundingClientRect();
    const margin = 8;
    const width = Math.max(pop.width || 248, 248);

    const top = isWide
      ? Math.max(margin, Math.min(anchor.bottom - pop.height, window.innerHeight - pop.height - margin))
      : Math.max(margin, Math.min(anchor.bottom + 8, window.innerHeight - pop.height - margin));
    const left = isWide
      ? Math.min(anchor.right + 10, window.innerWidth - width - margin)
      : Math.max(margin, Math.min(anchor.right - width, window.innerWidth - width - margin));

    menuRef.current.style.setProperty("--studio-popover-top", `${Math.round(top)}px`);
    menuRef.current.style.setProperty("--studio-popover-left", `${Math.round(left)}px`);
    menuRef.current.style.setProperty("--studio-popover-min-w", `${Math.round(width)}px`);
  }, [menuOpen, isWide]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (avatarRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return;
      }
      // Keep account menu open when interacting with nested CustomSelect portal listbox.
      if (target.closest('[role="listbox"]') || target.closest('[type="search"]')) {
        return;
      }
      setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        avatarRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const accountInitials = initialsFromName(session?.display_name);
  const accountSlot = (
    <button
      ref={avatarRef}
      type="button"
      aria-label={`${accountInitials} ${t("common.accountMenuTrigger")}`}
      aria-haspopup="dialog"
      aria-expanded={menuOpen}
      onClick={() => setMenuOpen((prev) => !prev)}
      className="studio-transition-fast inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-border-strong bg-primary-soft text-label-sm font-semibold text-primary cursor-pointer transition-colors hover:bg-chart-steel-tertiary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    >
      {accountInitials}
    </button>
  );

  return (
    <div className={isWide ? "flex min-h-screen flex-row overflow-x-clip bg-surface-canvas" : "flex min-h-screen flex-col overflow-x-clip bg-surface-canvas"}>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-sm focus:left-sm focus:studio-z-toast focus:rounded-sm focus:bg-primary focus:px-md focus:py-sm focus:text-label focus:text-on-primary"
      >
        {t("common.skipToContent")}
      </a>

      {isEmbedded ? null : isWide ? (
        <SidebarRail items={navItems} accountSlot={accountSlot} />
      ) : (
        <TopbarNarrow items={navItems} accountSlot={accountSlot} />
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <main
          id="main-content"
          aria-busy={isNavigating}
          className={
            visibleTasks.length > 0
              ? taskBarCollapsed
                ? "mx-auto flex w-full max-w-7xl min-w-0 flex-1 flex-col gap-lg p-page-padding pb-20"
                : "mx-auto flex w-full max-w-7xl min-w-0 flex-1 flex-col gap-lg p-page-padding pb-48"
              : "mx-auto flex w-full max-w-7xl min-w-0 flex-1 flex-col gap-lg p-page-padding"
          }
        >
          <OfflineBanner />
          <ErrorBoundary resetKey={pathname} contained>
            <Suspense fallback={<SkeletonCard variant="workspace" />}>
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      {!isEmbedded && menuOpen && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={menuRef}
              role="dialog"
              aria-label={t("common.accountMenuLabel")}
              className="studio-popover-pos studio-z-popover fixed flex w-64 flex-col gap-md rounded-xl border border-border bg-surface p-lg shadow-card"
            >
              {session ? (
                <div className="flex flex-col gap-xs border-b border-border pb-md">
                  <div className="flex items-center gap-sm">
                    <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary-soft text-label-sm font-semibold text-primary">
                      {initialsFromName(session.display_name)}
                    </span>
                    <div className="min-w-0">
                      <p className="m-0 truncate text-label font-semibold text-on-surface">
                        {session.display_name}
                      </p>
                      <StatusBadge variant="provisional" showIcon={false}>
                        <span data-testid="active-tenant-name">
                          {session.active_tenant.name}
                        </span>
                      </StatusBadge>
                    </div>
                  </div>
                </div>
              ) : null}

              {session && tenantOptions.length > 0 ? (
                <div className="flex flex-col gap-xs">
                  <label htmlFor="tenant-switcher" className="text-caption text-on-surface-muted">
                    {t("common.switchTenantLabel")}
                  </label>
                  <CustomSelect
                    id="tenant-switcher"
                    testId="tenant-switcher"
                    ariaLabel={t("common.switchTenantLabel")}
                    options={tenantOptions}
                    value={session.active_tenant.tenant_id}
                    disabled={switching}
                    onChange={(nextId) => {
                      void handleTenantChange(nextId);
                    }}
                    className="w-full"
                  />
                </div>
              ) : null}

              <div className="flex flex-col gap-xs">
                <Link
                  to="/account"
                  onClick={() => setMenuOpen(false)}
                  className="studio-transition-fast inline-flex h-select-height items-center gap-sm rounded-sm px-sm text-label-sm text-on-surface-body no-underline hover:bg-surface-soft hover:text-on-surface"
                >
                  <UserRound className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{t("common.navAccount")}</span>
                </Link>
                <Link
                  to="/projects"
                  onClick={() => setMenuOpen(false)}
                  className="studio-transition-fast inline-flex h-select-height items-center gap-sm rounded-sm px-sm text-label-sm text-on-surface-body no-underline hover:bg-surface-soft hover:text-on-surface"
                >
                  <FolderOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{t("common.navProjectsFull")}</span>
                </Link>
                <button
                  type="button"
                  onClick={() => setLocale(locale === "zh-CN" ? "en-US" : "zh-CN")}
                  className="studio-transition-fast inline-flex h-select-height w-full items-center gap-sm rounded-sm border-0 bg-transparent px-sm text-left text-label-sm text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface"
                >
                  <Globe className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{locale === "zh-CN" ? t("common.localeEn") : t("common.localeZh")}</span>
                </button>
              </div>

              <SecondaryButton
                size="sm"
                onClick={() => {
                  setMenuOpen(false);
                  void logout(false);
                }}
                className="w-full"
              >
                <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t("auth.logoutButton")}</span>
              </SecondaryButton>
            </div>,
            document.body,
          )
        : null}

      <GlobalTaskBar
        tasks={visibleTasks}
        collapsed={taskBarCollapsed}
        onCollapsedChange={setTaskBarCollapsed}
        onDismiss={dismissTask}
      />
    </div>
  );
}

export default ShellLayout;
