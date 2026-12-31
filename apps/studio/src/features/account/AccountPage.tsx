import { useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowUpRight,
  Building2,
  Globe,
  LogOut,
  ShieldAlert,
  UserRound,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { ApiProblem } from "../../api/http";
import { useGlobalTasks } from "../../app/useGlobalTasks";
import { NeutralBadge } from "../../components/ui/Badge";
import { SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import type { Locale } from "../../i18n/messages";
import { useI18n } from "../../i18n/useI18n";
import { clearThumbnailTicketCache } from "../assets/assetsApi";
import { useAuth } from "../auth/useAuth";
import { formatIsoDate } from "../billing/formatters";
import { SystemLinksPanel } from "../system/SystemLinksPanel";
import { getAccountMessages, type AccountMessages } from "./messages";

function initials(name: string | undefined): string {
  const clean = (name ?? "").trim();
  if (!clean) return "U";
  return clean.slice(0, 2).toUpperCase();
}

function mapRoleLabel(role: string, m: AccountMessages): string {
  if (role === "owner") return m.roleOwner;
  if (role === "admin") return m.roleAdmin;
  if (role === "billing_admin") return m.roleBillingAdmin;
  return m.roleMember;
}

function mapKindLabel(kind: string, m: AccountMessages): string {
  return kind === "personal" ? m.workspaceKindPersonal : m.workspaceKindTeam;
}

export function AccountPage() {
  const { locale, setLocale } = useI18n();
  const { session, isLoading, error, switchTenant, logout, refreshSession } = useAuth();
  const { tasks } = useGlobalTasks();
  const queryClient = useQueryClient();
  const m = getAccountMessages(locale);

  const [switchingTenantId, setSwitchingTenantId] = useState<string | null>(null);
  const [pendingSwitchTenantId, setPendingSwitchTenantId] = useState<string | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const [signOutAllOpen, setSignOutAllOpen] = useState(false);
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const [signingOut, setSigningOut] = useState(false);

  const hasRunningTasks = tasks.some((item) => item.status === "running");

  const executeTenantSwitch = async (targetTenantId: string) => {
    setSwitchError(null);
    setSwitchingTenantId(targetTenantId);
    try {
      await switchTenant(targetTenantId);
      clearThumbnailTicketCache();
      queryClient.removeQueries({
        predicate: (query) => !(query.queryKey[0] === "studio" && query.queryKey[1] === "auth"),
      });
      await queryClient.invalidateQueries({
        predicate: (query) => !(query.queryKey[0] === "studio" && query.queryKey[1] === "auth"),
      });
    } catch (err) {
      const forbidden = err instanceof ApiProblem && err.problem.status === 403;
      setSwitchError(forbidden ? m.switchForbiddenError : m.switchErrorFallback);
    } finally {
      setSwitchingTenantId(null);
    }
  };

  const handleRequestSwitch = (targetTenantId: string) => {
    if (targetTenantId === session?.active_tenant.tenant_id) return;
    if (hasRunningTasks) {
      setPendingSwitchTenantId(targetTenantId);
      return;
    }
    void executeTenantSwitch(targetTenantId);
  };

  const handleLogout = async (allDevices: boolean) => {
    setSignOutError(null);
    setSigningOut(true);
    try {
      await queryClient.cancelQueries();
      clearThumbnailTicketCache();
      await logout(allDevices);
    } catch {
      setSignOutError(m.signOutError);
    } finally {
      setSigningOut(false);
    }
  };

  if (isLoading) {
    return (
      <div className="flex flex-col gap-lg">
        <header>
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
        </header>
        <div className="grid grid-cols-1 gap-card-gap lg:grid-cols-2">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      </div>
    );
  }

  const isForbidden = error instanceof ApiProblem && error.problem.status === 403;

  if (isForbidden) {
    return (
      <div className="flex flex-col gap-lg">
        <header>
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
        </header>
        <Card>
          <EmptyStateBlock
            icon={ShieldAlert}
            title={m.forbiddenTitle}
            description={m.forbiddenDescription}
            actionSlot={
              <Link
                to="/login"
                className="studio-transition-fast inline-flex h-btn-height items-center rounded-sm bg-primary px-md text-label text-on-primary no-underline hover:bg-primary-hover"
              >
                {m.reSignIn}
              </Link>
            }
          />
        </Card>
      </div>
    );
  }

  if (error || !session) {
    return (
      <div className="flex flex-col gap-lg">
        <header>
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
        </header>
        <Card>
          <EmptyStateBlock
            icon={AlertCircle}
            title={m.loadError}
            description={m.profileReadOnlyNote}
            actionLabel={m.retry}
            onAction={() => void refreshSession()}
          />
        </Card>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-col gap-xs">
        <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
        <p className="m-0 text-body-sm text-on-surface-muted">{m.subtitle}</p>
      </header>

      <div className="grid grid-cols-1 gap-card-gap lg:grid-cols-2">
        {/* Read-only Profile Card (never displays internal user_id) */}
        <Card>
          <CardHeader>
            <span className="inline-flex items-center gap-sm">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
                <UserRound className="h-lg w-lg" aria-hidden="true" />
              </span>
              <CardTitle>{m.profileTitle}</CardTitle>
            </span>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <div className="flex items-center gap-md">
              <span className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-primary-soft text-card-title text-primary">
                {initials(session.display_name)}
              </span>
              <div className="min-w-0">
                <p className="m-0 truncate text-section-title text-on-surface">
                  {session.display_name}
                </p>
                <p className="m-0 truncate text-body-sm text-on-surface-muted">
                  {session.email_masked ?? m.profileEmailMissing}
                </p>
              </div>
            </div>

            <dl className="m-0 grid grid-cols-1 gap-sm sm:grid-cols-2">
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.profileNameLabel}</dt>
                <dd className="m-0 text-label text-on-surface">{session.display_name}</dd>
              </SurfaceWell>
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.profileEmailLabel}</dt>
                <dd className="m-0 text-label text-on-surface">
                  {session.email_masked ?? m.profileEmailMissing}
                </dd>
              </SurfaceWell>
              <SurfaceWell className="flex flex-col gap-xs sm:col-span-2">
                <dt className="text-caption text-on-surface-muted">{m.profileExpiryLabel}</dt>
                <dd className="m-0 text-label text-on-surface tabular-nums">
                  {formatIsoDate(session.expires_at)}
                </dd>
              </SurfaceWell>
            </dl>
            <p className="m-0 text-caption text-on-surface-muted">{m.profileReadOnlyNote}</p>
          </CardContent>
        </Card>

        {/* Workspaces Card */}
        <Card>
          <CardHeader>
            <span className="inline-flex items-center gap-sm">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
                <Building2 className="h-lg w-lg" aria-hidden="true" />
              </span>
              <CardTitle>{m.workspacesTitle}</CardTitle>
            </span>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <p className="m-0 text-body-sm text-on-surface-body">{m.workspacesDescription}</p>

            {switchError ? (
              <div
                role="alert"
                className="flex items-center gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
              >
                <AlertCircle className="h-lg w-lg shrink-0" aria-hidden="true" />
                <span>{switchError}</span>
              </div>
            ) : null}

            {session.tenants.length === 0 ? (
              <EmptyStateBlock
                icon={Building2}
                title={m.workspacesEmptyTitle}
                description={m.workspacesEmptyDescription}
              />
            ) : (
              <ul className="m-0 flex list-none flex-col gap-sm p-0">
                {session.tenants.map((tenant) => {
                  const isActive = tenant.tenant_id === session.active_tenant.tenant_id;
                  const isSwitching = switchingTenantId === tenant.tenant_id;
                  return (
                    <li key={tenant.tenant_id}>
                      <SurfaceWell className="flex flex-wrap items-center justify-between gap-sm">
                        <div className="flex min-w-0 flex-col gap-xs">
                          <span className="truncate text-label font-semibold text-on-surface">
                            {tenant.name}
                          </span>
                          <div className="flex flex-wrap items-center gap-xs">
                            <NeutralBadge>{mapKindLabel(tenant.kind, m)}</NeutralBadge>
                            <NeutralBadge>{mapRoleLabel(tenant.role, m)}</NeutralBadge>
                          </div>
                        </div>

                        {isActive ? (
                          <StatusBadge variant="success">{m.workspaceActiveBadge}</StatusBadge>
                        ) : (
                          <SecondaryButton
                            size="sm"
                            disabled={Boolean(switchingTenantId)}
                            onClick={() => handleRequestSwitch(tenant.tenant_id)}
                          >
                            {isSwitching ? m.workspaceSwitching : m.workspaceSwitchButton}
                          </SecondaryButton>
                        )}
                      </SurfaceWell>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Language & Help */}
      <Card>
        <CardHeader>
          <span className="inline-flex items-center gap-sm">
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
              <Globe className="h-lg w-lg" aria-hidden="true" />
            </span>
            <CardTitle>{m.preferencesTitle}</CardTitle>
          </span>
          <Link
            to="/account/about"
            className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:text-primary-hover focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <span>{m.openSystemPage}</span>
            <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          </Link>
        </CardHeader>
        <CardContent className="flex flex-col gap-lg">
          <div className="flex flex-wrap items-center justify-between gap-sm">
            <div className="flex flex-col gap-xs">
              <span className="text-label text-on-surface">{m.languageLabel}</span>
              <span className="text-caption text-on-surface-muted">{m.languageHint}</span>
            </div>
            <SegmentedControl<Locale>
              ariaLabel={m.languageLabel}
              value={locale}
              onChange={setLocale}
              options={[
                { value: "zh-CN", label: m.languageZh },
                { value: "en-US", label: m.languageEn },
              ]}
            />
          </div>

          <SystemLinksPanel enabled={!signingOut && Boolean(session)} />
        </CardContent>
      </Card>

      {/* Security / Sign out */}
      <Card>
        <CardHeader>
          <span className="inline-flex items-center gap-sm">
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
              <LogOut className="h-lg w-lg" aria-hidden="true" />
            </span>
            <CardTitle>{m.securityTitle}</CardTitle>
          </span>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          <p className="m-0 text-body-sm text-on-surface-body">{m.securityDescription}</p>
          {signOutError ? (
            <div
              role="alert"
              className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
            >
              {signOutError}
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-sm">
            <SecondaryButton disabled={signingOut} onClick={() => void handleLogout(false)}>
              <LogOut className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{m.signOutButton}</span>
            </SecondaryButton>
            <SecondaryButton
              variant="destructive"
              disabled={signingOut}
              onClick={() => setSignOutAllOpen(true)}
            >
              <span>{m.signOutAllButton}</span>
            </SecondaryButton>
          </div>
        </CardContent>
      </Card>

      <ConfirmDialog
        open={Boolean(pendingSwitchTenantId)}
        onOpenChange={(open) => {
          if (!open) setPendingSwitchTenantId(null);
        }}
        title={m.switchConfirmTitle}
        description={m.switchConfirmDescription}
        confirmLabel={m.switchConfirmAction}
        onConfirm={() => {
          const target = pendingSwitchTenantId;
          setPendingSwitchTenantId(null);
          if (target) void executeTenantSwitch(target);
        }}
      />

      <ConfirmDialog
        open={signOutAllOpen}
        onOpenChange={setSignOutAllOpen}
        title={m.signOutAllConfirmTitle}
        description={m.signOutAllConfirmDescription}
        variant="destructive"
        confirmLabel={m.signOutAllConfirmAction}
        onConfirm={() => void handleLogout(true)}
      />
    </div>
  );
}

export default AccountPage;
