import {
  Clapperboard,
  Globe,
  Images,
  Info,
  Package,
  Sparkles,
  Wallet,
} from "lucide-react";
import { useMemo, useState } from "react";

import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  CreditEstimateBar,
  CustomCheckbox,
  CustomSelect,
  DataTable,
  EmptyStateBlock,
  GlassTooltip,
  GlobalTaskBar,
  NeutralBadge,
  PrimaryButton,
  ProgressBar,
  RiskBadge,
  SecondaryButton,
  SegmentedControl,
  SidebarRail,
  SkeletonCard,
  StatusBadge,
  StickyBar,
  SurfaceWell,
  Textarea,
  TextInput,
  TopbarNarrow,
  UploadDropzone,
  VideoPlayer,
  type CheckboxState,
  type DataTableColumn,
  type NavItemSpec,
  type SortDirection,
} from "../../components/ui";
import { useI18n } from "../../i18n/useI18n";
import { getShowcaseMessages } from "./showcaseMessages";

interface SampleRow {
  id: string;
  point: string;
  status: "success" | "provisional" | "neutral";
  credits: number;
}

export function ComponentShowcasePage() {
  const { locale, setLocale, t } = useI18n();
  const s = getShowcaseMessages(locale);

  const [segment, setSegment] = useState("grid");
  const [ratio, setRatio] = useState("9:16");
  const [market, setMarket] = useState("us");
  const [cbUnchecked, setCbUnchecked] = useState(false);
  const [cbChecked, setCbChecked] = useState(true);
  const [cbMixed, setCbMixed] = useState<CheckboxState>("indeterminate");
  const [defaultDialogOpen, setDefaultDialogOpen] = useState(false);
  const [dangerDialogOpen, setDangerDialogOpen] = useState(false);
  const [lastConfirmed, setLastConfirmed] = useState("");
  const [sortKey, setSortKey] = useState("credits");
  const [sortDir, setSortDir] = useState<SortDirection>("asc");
  const [emptyNoticeCount, setEmptyNoticeCount] = useState(0);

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

  const marketOptions = useMemo(
    () => [
      { value: "us", label: s.marketUs },
      { value: "uk", label: s.marketUk },
      { value: "de", label: s.marketDe },
      { value: "fr", label: s.marketFr },
      { value: "jp", label: s.marketJp },
      { value: "ca", label: s.marketCa },
      { value: "au", label: s.marketAu },
      { value: "sg", label: s.marketSg },
      { value: "es", label: s.marketEs },
      { value: "it", label: s.marketIt },
    ],
    [s],
  );

  const rows = useMemo<SampleRow[]>(() => {
    const base: SampleRow[] = [
      { id: "r1", point: s.row1Point, status: "success", credits: 20 },
      { id: "r2", point: s.row2Point, status: "provisional", credits: 40 },
      { id: "r3", point: s.row3Point, status: "neutral", credits: 10 },
    ];
    return [...base].sort((a, b) => {
      const mul = sortDir === "asc" ? 1 : -1;
      if (sortKey === "credits") return (a.credits - b.credits) * mul;
      return a.point.localeCompare(b.point) * mul;
    });
  }, [s, sortKey, sortDir]);

  const columns: DataTableColumn<SampleRow>[] = [
    { key: "point", header: s.colPoint, sortable: true, render: (row) => row.point },
    {
      key: "status",
      header: s.colStatus,
      render: (row) => (
        <StatusBadge variant={row.status}>
          {row.status === "success"
            ? s.badgeStatusSuccess
            : row.status === "provisional"
              ? s.badgeStatusProvisional
              : s.badgeStatusNeutral}
        </StatusBadge>
      ),
    },
    { key: "credits", header: s.colCredits, numeric: true, sortable: true, render: (row) => row.credits },
  ];

  const handleSort = (key: string) => {
    if (key === sortKey) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("asc");
    }
  };

  return (
    <main
      data-testid="studio-component-showcase"
      className="min-h-screen overflow-x-clip bg-surface-canvas px-page-padding py-xl"
    >
      <div className="mx-auto flex w-full max-w-6xl min-w-0 flex-col gap-lg">
        <header className="flex flex-wrap items-center justify-between gap-md">
          <div className="flex flex-col gap-xs">
            <div className="flex flex-wrap items-center gap-sm">
              <h1 className="m-0 text-page-title text-on-surface">{s.title}</h1>
              <StatusBadge variant="provisional">{s.badgeDevOnly}</StatusBadge>
            </div>
            <p className="m-0 text-body-sm text-on-surface-muted">{s.subtitle}</p>
          </div>
          <SecondaryButton
            size="sm"
            onClick={() => setLocale(locale === "zh-CN" ? "en-US" : "zh-CN")}
          >
            <Globe className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{locale === "zh-CN" ? t("common.localeEn") : t("common.localeZh")}</span>
          </SecondaryButton>
        </header>

        {/* 1. Buttons */}
        <Card data-testid="showcase-buttons">
          <CardHeader>
            <CardTitle>{s.secButtons}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-sm">
            <PrimaryButton>{s.btnPrimary}</PrimaryButton>
            <PrimaryButton size="sm">{s.btnPrimarySm}</PrimaryButton>
            <PrimaryButton loading>{s.btnPrimaryLoading}</PrimaryButton>
            <PrimaryButton disabled>{s.btnPrimaryDisabled}</PrimaryButton>
            <SecondaryButton>{s.btnSecondary}</SecondaryButton>
            <SecondaryButton variant="destructive">{s.btnSecondaryDestructive}</SecondaryButton>
            <SecondaryButton disabled>{s.btnSecondaryDisabled}</SecondaryButton>
          </CardContent>
        </Card>

        {/* 2. SegmentedControl */}
        <Card data-testid="showcase-segmented">
          <CardHeader>
            <CardTitle>{s.secSegmented}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-md">
            <SegmentedControl
              ariaLabel={s.segAriaLabel}
              value={segment}
              onChange={setSegment}
              options={[
                { value: "grid", label: s.segOptGrid },
                { value: "list", label: s.segOptList },
                { value: "timeline", label: s.segOptTimeline },
              ]}
            />
            <NeutralBadge>{segment}</NeutralBadge>
          </CardContent>
        </Card>

        {/* 3. Surfaces & StickyBar */}
        <Card data-testid="showcase-surfaces">
          <CardHeader>
            <CardTitle>{s.secSurfaces}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2">
              <Card compact>
                <h3 className="m-0 text-section-title text-on-surface">{s.cardTitleDefault}</h3>
                <p className="mt-xs mb-0 text-body-sm text-on-surface-body">{s.cardBodyDefault}</p>
              </Card>
              <Card compact interactive>
                <h3 className="m-0 text-section-title text-on-surface">{s.cardTitleInteractive}</h3>
                <p className="mt-xs mb-0 text-body-sm text-on-surface-body">{s.cardBodyInteractive}</p>
              </Card>
            </div>
            <SurfaceWell>{s.wellText}</SurfaceWell>
            <StickyBar sticky={false}>
              <span className="text-label text-on-surface">{s.stickyBarLabel}</span>
              <SecondaryButton size="sm">{s.stickyBarAction}</SecondaryButton>
            </StickyBar>
          </CardContent>
        </Card>

        {/* 4. CustomSelect */}
        <Card data-testid="showcase-select">
          <CardHeader>
            <CardTitle>{s.secSelect}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-md md:grid-cols-3">
            <div className="flex flex-col gap-xs">
              <label htmlFor="showcase-select-ratio" className="text-label-sm text-on-surface-body">
                {s.selectNormalLabel}
              </label>
              <CustomSelect
                id="showcase-select-ratio"
                testId="showcase-select-ratio"
                ariaLabel={s.selectNormalLabel}
                value={ratio}
                onChange={setRatio}
                options={[
                  { value: "9:16", label: s.optRatio916 },
                  { value: "16:9", label: s.optRatio169 },
                  { value: "1:1", label: s.optRatio11 },
                  { value: "4:5", label: s.optRatio45 },
                ]}
              />
            </div>
            <div className="flex flex-col gap-xs">
              <label htmlFor="showcase-select-market" className="text-label-sm text-on-surface-body">
                {s.selectSearchLabel}
              </label>
              <CustomSelect
                id="showcase-select-market"
                testId="showcase-select-market"
                ariaLabel={s.selectSearchLabel}
                value={market}
                onChange={setMarket}
                options={marketOptions}
              />
            </div>
            <div className="flex flex-col gap-xs">
              <label htmlFor="showcase-select-disabled" className="text-label-sm text-on-surface-body">
                {s.selectDisabledLabel}
              </label>
              <CustomSelect
                id="showcase-select-disabled"
                ariaLabel={s.selectDisabledLabel}
                value="9:16"
                onChange={() => {}}
                disabled
                options={[{ value: "9:16", label: s.optRatio916 }]}
              />
            </div>
          </CardContent>
        </Card>

        {/* 5. CustomCheckbox */}
        <Card data-testid="showcase-checkbox">
          <CardHeader>
            <CardTitle>{s.secCheckbox}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-lg">
            <CustomCheckbox
              id="showcase-cb-unchecked"
              checked={cbUnchecked}
              onChange={setCbUnchecked}
              label={s.cbUnchecked}
            />
            <CustomCheckbox
              id="showcase-cb-checked"
              checked={cbChecked}
              onChange={setCbChecked}
              label={s.cbChecked}
            />
            <CustomCheckbox
              id="showcase-cb-mixed"
              checked={cbMixed}
              onChange={(next) => setCbMixed(next)}
              label={s.cbIndeterminate}
            />
            <CustomCheckbox
              id="showcase-cb-disabled"
              checked={true}
              disabled
              onChange={() => {}}
              label={s.cbDisabled}
            />
          </CardContent>
        </Card>

        {/* 6. Badges */}
        <Card data-testid="showcase-badges">
          <CardHeader>
            <CardTitle>{s.secBadges}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-sm">
            <RiskBadge>{s.badgeRiskFail}</RiskBadge>
            <RiskBadge>{s.badgeRiskBlocked}</RiskBadge>
            <NeutralBadge>{s.badgeNeutralQueue}</NeutralBadge>
            <NeutralBadge>{s.badgeNeutralDraft}</NeutralBadge>
            <StatusBadge variant="success">{s.badgeStatusSuccess}</StatusBadge>
            <StatusBadge variant="provisional">{s.badgeStatusProvisional}</StatusBadge>
            <StatusBadge variant="risk">{s.badgeStatusRisk}</StatusBadge>
            <StatusBadge variant="neutral">{s.badgeStatusNeutral}</StatusBadge>
          </CardContent>
        </Card>

        {/* 7. Navigation Previews */}
        <Card data-testid="showcase-nav">
          <CardHeader>
            <CardTitle>{s.secNav}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <div className="overflow-x-auto">
              <TopbarNarrow items={navItems} preview navLabel={`${t("common.primaryNavLabel")} (TopbarNarrow)`} />
            </div>
            <div className="flex flex-wrap items-start gap-md">
              <SidebarRail items={navItems} preview navLabel={`${t("common.primaryNavLabel")} (SidebarRail)`} />
            </div>
          </CardContent>
        </Card>

        {/* 8. GlassTooltip */}
        <Card data-testid="showcase-tooltip">
          <CardHeader>
            <CardTitle>{s.secTooltip}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-sm">
            <GlassTooltip content={s.tooltipContent}>
              <SecondaryButton size="sm">
                <Info className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{s.tooltipTrigger}</span>
              </SecondaryButton>
            </GlassTooltip>
          </CardContent>
        </Card>

        {/* 9. TextInput & Textarea */}
        <Card data-testid="showcase-inputs">
          <CardHeader>
            <CardTitle>{s.secInputs}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-md md:grid-cols-2">
            <TextInput label={s.inputLabel} placeholder={s.inputPlaceholder} hint={s.inputHint} />
            <TextInput label={s.inputErrorLabel} defaultValue="" error={s.inputErrorMsg} />
            <TextInput label={s.inputReadOnlyLabel} defaultValue={s.inputReadOnlyVal} readOnly />
            <TextInput label={s.inputDisabledLabel} defaultValue={s.inputReadOnlyVal} disabled />
            <Textarea label={s.textareaLabel} placeholder={s.textareaPlaceholder} />
            <Textarea label={s.textareaDisabledLabel} defaultValue={s.inputReadOnlyVal} disabled />
          </CardContent>
        </Card>

        {/* 10. ConfirmDialog */}
        <Card data-testid="showcase-dialog">
          <CardHeader>
            <CardTitle>{s.secDialog}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-sm">
            <PrimaryButton onClick={() => setDefaultDialogOpen(true)}>
              {s.dialogOpenDefault}
            </PrimaryButton>
            <SecondaryButton variant="destructive" onClick={() => setDangerDialogOpen(true)}>
              {s.dialogOpenDestructive}
            </SecondaryButton>
            {lastConfirmed ? <StatusBadge variant="success">{lastConfirmed}</StatusBadge> : null}
            <ConfirmDialog
              open={defaultDialogOpen}
              onOpenChange={setDefaultDialogOpen}
              title={s.dialogTitleDefault}
              description={s.dialogDescDefault}
              onConfirm={() => setLastConfirmed(s.dialogConfirmedDefault)}
            />
            <ConfirmDialog
              open={dangerDialogOpen}
              onOpenChange={setDangerDialogOpen}
              title={s.dialogTitleDestructive}
              description={s.dialogDescDestructive}
              variant="destructive"
              onConfirm={() => setLastConfirmed(s.dialogConfirmedDestructive)}
            />
          </CardContent>
        </Card>

        {/* 11. DataTable */}
        <Card data-testid="showcase-table">
          <CardHeader>
            <CardTitle>{s.secTable}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <DataTable
              caption={s.tableCaption}
              columns={columns}
              rows={rows}
              getRowKey={(row) => row.id}
              isHighlighted={(row) => row.id === "r2"}
              sortKey={sortKey}
              sortDirection={sortDir}
              onSort={handleSort}
            />
            <div className="grid grid-cols-1 gap-md md:grid-cols-2">
              <div className="flex flex-col gap-xs">
                <span className="text-caption text-on-surface-muted">{s.tableLoadingTitle}</span>
                <DataTable
                  caption={s.tableLoadingTitle}
                  columns={columns}
                  rows={[]}
                  getRowKey={(row) => row.id}
                  loading
                />
              </div>
              <div className="flex flex-col gap-xs">
                <span className="text-caption text-on-surface-muted">{s.tableEmptyStateTitle}</span>
                <DataTable
                  caption={s.tableEmptyStateTitle}
                  columns={columns}
                  rows={[]}
                  getRowKey={(row) => row.id}
                />
              </div>
            </div>
          </CardContent>
        </Card>

        {/* 12. ProgressBar */}
        <Card data-testid="showcase-progress">
          <CardHeader>
            <CardTitle>{s.secProgress}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <div className="flex flex-col gap-xs">
              <span className="text-label-sm text-on-surface-body">{s.progRunning}</span>
              <ProgressBar value={60} label={s.progRunning} />
            </div>
            <div className="flex flex-col gap-xs">
              <span className="text-label-sm text-on-surface-body">{s.progDone}</span>
              <ProgressBar value={100} label={s.progDone} />
            </div>
            <div className="flex flex-col gap-xs">
              <span className="text-label-sm text-risk">{s.progRisk}</span>
              <ProgressBar value={35} variant="risk" label={s.progRisk} />
            </div>
          </CardContent>
        </Card>

        {/* 13. VideoPlayer */}
        <Card data-testid="showcase-video">
          <CardHeader>
            <CardTitle>{s.secVideo}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-lg md:grid-cols-2">
            <div className="flex flex-col gap-xs">
              <span className="text-caption text-on-surface-muted">{s.videoLabelLandscape}</span>
              <VideoPlayer
                aspectRatio="16:9"
                durationSeconds={15}
                captionText={s.videoCaption}
                ariaLabel={s.videoLabelLandscape}
              />
            </div>
            <div className="flex flex-col gap-xs">
              <span className="text-caption text-on-surface-muted">{s.videoLabelSquare}</span>
              <VideoPlayer
                aspectRatio="1:1"
                durationSeconds={30}
                captionText={s.videoCaption}
                ariaLabel={s.videoLabelSquare}
              />
            </div>
          </CardContent>
        </Card>

        {/* 14. UploadDropzone */}
        <Card data-testid="showcase-upload">
          <CardHeader>
            <CardTitle>{s.secUpload}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-md md:grid-cols-2">
            <UploadDropzone
              accept=".png,.jpg,.jpeg,.webp"
              acceptedFormatsLabel={s.uploadFormats}
              maxSizeBytes={10 * 1024 * 1024}
              maxSizeLabel={s.uploadMaxSize}
            />
            <UploadDropzone
              acceptedFormatsLabel={s.uploadFormats}
              maxSizeLabel={s.uploadMaxSize}
              state="uploading"
              progress={65}
              fileName={s.uploadSampleFile}
              onCancel={() => {}}
            />
            <UploadDropzone
              acceptedFormatsLabel={s.uploadFormats}
              maxSizeLabel={s.uploadMaxSize}
              state="error"
              errorMessage={s.uploadErrText}
            />
            <UploadDropzone
              acceptedFormatsLabel={s.uploadFormats}
              maxSizeLabel={s.uploadMaxSize}
              state="uploaded"
              fileName={s.uploadSampleFile}
              onClear={() => {}}
            />
          </CardContent>
        </Card>

        {/* 15. CreditEstimateBar (sample prop values only; component contains zero hardcoded prices) */}
        <Card data-testid="showcase-credit">
          <CardHeader>
            <CardTitle>{s.secCredit}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-sm">
            <CreditEstimateBar
              estimatedCredits={100}
              provisional
              availableCredits={520}
              unitNote={s.creditNote}
              actionSlot={<PrimaryButton size="sm">{s.creditAction}</PrimaryButton>}
            />
            <CreditEstimateBar
              estimatedCredits={100}
              provisional
              availableCredits={20}
              unitNote={s.creditNote}
            />
            <CreditEstimateBar
              estimatedCredits={100}
              provisional
              availableCredits={null}
              unitNote={s.creditNote}
            />
            <CreditEstimateBar
              estimatedCredits={100}
              provisional={false}
              availableCredits={520}
              unitNote={s.creditNote}
            />
          </CardContent>
        </Card>

        {/* 16. SkeletonCard */}
        <Card data-testid="showcase-skeleton">
          <CardHeader>
            <CardTitle>{s.secSkeleton}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <SkeletonCard variant="list" />
            <SkeletonCard variant="table" />
          </CardContent>
        </Card>

        {/* 17. EmptyStateBlock */}
        <Card data-testid="showcase-empty">
          <CardHeader>
            <CardTitle>{s.secEmpty}</CardTitle>
          </CardHeader>
          <CardContent>
            <EmptyStateBlock
              icon={Clapperboard}
              title={s.emptyTitle}
              description={s.emptyDesc}
              actionLabel={s.emptyAction}
              onAction={() => setEmptyNoticeCount((n) => n + 1)}
            />
            {emptyNoticeCount > 0 ? (
              <div className="flex justify-center">
                <NeutralBadge>{emptyNoticeCount}</NeutralBadge>
              </div>
            ) : null}
          </CardContent>
        </Card>

        {/* 18. GlobalTaskBar */}
        <Card data-testid="showcase-taskbar">
          <CardHeader>
            <CardTitle>{s.secTaskBar}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-md md:grid-cols-2">
            <GlobalTaskBar
              inlinePreview
              regionLabel={s.taskRunningTitle}
              tasks={[
                {
                  id: "t-run",
                  projectId: "proj-run",
                  title: s.taskRunningTitle,
                  summary: s.taskRunningSummary,
                  progress: 60,
                  status: "running",
                },
              ]}
              onDismiss={() => {}}
            />
            <GlobalTaskBar
              inlinePreview
              defaultCollapsed
              regionLabel={s.taskDoneTitle}
              tasks={[
                {
                  id: "t-col",
                  projectId: "proj-col",
                  title: s.taskDoneTitle,
                  summary: s.taskDoneSummary,
                  status: "completed",
                },
              ]}
            />
            <GlobalTaskBar
              inlinePreview
              regionLabel={s.taskFailTitle}
              tasks={[
                {
                  id: "t-fail",
                  projectId: "proj-fail",
                  title: s.taskFailTitle,
                  summary: s.taskFailSummary,
                  status: "failed",
                },
              ]}
              onDismiss={() => {}}
            />
            <GlobalTaskBar
              inlinePreview
              regionLabel={s.taskReconTitle}
              tasks={[
                {
                  id: "t-recon",
                  projectId: "proj-recon",
                  title: s.taskReconTitle,
                  summary: s.taskReconSummary,
                  status: "pending_reconciliation",
                },
              ]}
            />
          </CardContent>
        </Card>
      </div>
    </main>
  );
}

export default ComponentShowcasePage;
