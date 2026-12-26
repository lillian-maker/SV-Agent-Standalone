import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  ApiProblem,
  api,
  type ProviderKind,
  type ProviderSetting,
} from "../api/client";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DiagnosticBundleSection } from "../components/DiagnosticBundleSection";
import { ErrorStateCard } from "../components/ErrorStateCard";
import { ProviderSetupWizard } from "../components/ProviderSetupWizard";
import {
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../features/operationRecovery";
import {
  formatTimeZh,
} from "../features/sv-agent/labels";

const KIND_LABELS: Record<ProviderKind, string> = {
  text: "文本",
  image: "图片",
  video: "视频",
  voice: "配音",
  music: "音乐",
};

const VERIFY_LABELS: Record<"unconfigured" | "configured_unverified" | "verified", string> = {
  unconfigured: "未配置",
  configured_unverified: "已配置未验证",
  verified: "已验证",
};

const TOKEN_STORAGE_KEY = "settings-write-token";

function readWriteToken(): string {
  return safeSessionGetItem(TOKEN_STORAGE_KEY) ?? "";
}

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

function ProviderCard({
  setting,
  writeToken,
  canWrite,
  encryptionConfigured,
  writeAccessMode,
}: {
  setting: ProviderSetting;
  writeToken: string;
  canWrite: boolean;
  encryptionConfigured: boolean;
  writeAccessMode: "oidc_governance" | "settings_token_required" | "forbidden";
}) {
  const queryClient = useQueryClient();
  const [baseUrl, setBaseUrl] = useState(setting.base_url);
  const [model, setModel] = useState(setting.model);
  const [apiKey, setApiKey] = useState("");
  const [enabled, setEnabled] = useState(setting.enabled);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);

  const save = useMutation({
    mutationFn: () =>
      api.updateProviderSetting(
        setting.provider_key,
        {
          base_url: baseUrl,
          model,
          enabled,
          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
        },
        writeToken || undefined,
      ),
    onSuccess: async (result) => {
      const enteredKey = apiKey.trim();
      setApiKey("");
      setNotice(
        enteredKey
          ? `已保存新密钥（尾号 ${result.masked_key ?? "···"}）。请点击“测试连接”重新验证。`
          : "已保存，密钥未改动。",
      );
      await queryClient.invalidateQueries({ queryKey: ["provider-settings"] });
    },
  });

  const test = useMutation({
    mutationFn: () =>
      api.testProviderSetting(setting.provider_key, writeToken || undefined),
    onSuccess: async (result) => {
      setNotice(result.detail);
      await queryClient.invalidateQueries({ queryKey: ["provider-settings"] });
    },
  });

  const remove = useMutation({
    mutationFn: () =>
      api.deleteProviderSetting(setting.provider_key, writeToken || undefined),
    onSuccess: async () => {
      setApiKey("");
      setNotice("已清除服务端密钥。");
      await queryClient.invalidateQueries({ queryKey: ["provider-settings"] });
    },
  });

  function removeSetting() {
    setConfirmClearOpen(true);
  }

  const probeSupported = setting.probe_supported ?? true;
  const verificationStatus =
    setting.verification_status ??
    (setting.configured && setting.enabled ? "configured_unverified" : "unconfigured");
  const canSave = canWrite && encryptionConfigured;
  const error = problemMessage(save.error ?? test.error ?? remove.error);
  const pending = save.isPending || test.isPending || remove.isPending;

  return (
    <article
      className="provider-card"
      id={`provider-card-${setting.provider_key}`}
      data-provider-key={setting.provider_key}
    >
      <header>
        <div>
          <h2>{setting.label}</h2>
          <p>{setting.kinds.map((kind) => KIND_LABELS[kind]).join(" · ")} · {setting.role}</p>
        </div>
        <div className="provider-badges">
          <span className={setting.configured ? "provider-state provider-state-on" : "provider-state"}>
            {setting.configured
              ? setting.source === "environment"
                ? "环境变量"
                : "已配置"
              : "未配置"}
          </span>
          <span
            className={`provider-verify-badge provider-verify-${verificationStatus}`}
            data-testid={`verify-status-${setting.provider_key}`}
          >
            {VERIFY_LABELS[verificationStatus]}
          </span>
        </div>
      </header>

      {setting.configured && (
        <p className="provider-masked">
          当前密钥 <code>{setting.masked_key}</code>
          {setting.revision !== null ? ` · 版本 ${setting.revision}` : ""}
          {setting.verified_at ? ` · 验证于 ${formatTimeZh(setting.verified_at)}` : ""}
        </p>
      )}

      {setting.probe_proof_scope && (
        <p className="provider-hint">{setting.probe_proof_scope}</p>
      )}
      {!probeSupported && (
        <p className="provider-hint">
          <strong>不支持免费探活</strong>
          {setting.manual_verification_hint ? `：${setting.manual_verification_hint}` : ""}
        </p>
      )}

      <label>
        接口地址
        <input
          value={baseUrl}
          onChange={(event) => setBaseUrl(event.target.value)}
          spellCheck={false}
        />
      </label>

      <label>
        模型
        <input
          value={model}
          onChange={(event) => setModel(event.target.value)}
          list={`models-${setting.provider_key}`}
          spellCheck={false}
        />
        <datalist id={`models-${setting.provider_key}`}>
          {setting.candidate_models.map((candidate) => (
            <option key={candidate} value={candidate} />
          ))}
        </datalist>
      </label>

      <label>
        {setting.provider_key === "tencent_mps"
          ? "SecretId:SecretKey"
          : setting.provider_key === "tencent_vod_aigc"
            ? "SubAppId:SecretId:SecretKey"
            : "API Key"}
        <input
          type="password"
          value={apiKey}
          onChange={(event) => setApiKey(event.target.value)}
          placeholder={
            setting.provider_key === "tencent_mps"
              ? "AKID...:SecretKey"
              : setting.provider_key === "tencent_vod_aigc"
                ? "1234567890:AKID...:SecretKey"
                : setting.configured
                  ? "留空则保留现有密钥"
                  : "输入密钥"
          }
          autoComplete="new-password"
          spellCheck={false}
        />
      </label>

      {setting.provider_key === "tencent_mps" && (
        <p className="provider-hint">
          腾讯云 MPS 使用 SecretId 与 SecretKey，用冒号连接；不是 TokenHub 的{" "}
          <code>sk-</code> key。音色 ID 在项目的 brief 中以{" "}
          <code>voice_id</code> 填写。
        </p>
      )}

      {setting.provider_key === "tencent_vod_aigc" && (
        <p className="provider-hint">
          VOD AIGC 使用点播应用 ID、SecretId 与 SecretKey，用冒号连接；也可以分三行填写。
          图像模型写成 <code>OG:image2_high</code> 这种{" "}
          <code>ModelName:ModelVersion</code> 形式。
        </p>
      )}

      <label className="provider-toggle">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => setEnabled(event.target.checked)}
        />
        启用此 provider
      </label>

      {!encryptionConfigured && (
        <p className="provider-hint">
          未配置加密密钥 <code>REM_CREDENTIAL_ENCRYPTION_KEY</code>，保存已禁用。
        </p>
      )}

      {!canWrite && writeAccessMode === "settings_token_required" && (
        <p className="provider-hint">已在服务端写保护；输入写入令牌后可操作。</p>
      )}
      {!canWrite && writeAccessMode === "forbidden" && (
        <p className="provider-hint">当前角色无治理写权限，仅可只读查看配置。</p>
      )}

      <div className="provider-actions">
        <button
          className="button button-primary"
          type="button"
          onClick={() => save.mutate()}
          disabled={!canSave || pending}
        >
          {save.isPending ? "保存中…" : "保存"}
        </button>
        {probeSupported && (
          <button
            className="button button-secondary"
            type="button"
            onClick={() => test.mutate()}
            disabled={!canWrite || !setting.configured || pending}
          >
            {test.isPending ? "测试中…" : "测试连接"}
          </button>
        )}
        {setting.source === "database" && (
          <button
            className="button button-secondary provider-danger"
            type="button"
            onClick={removeSetting}
            disabled={!canWrite || pending}
          >
            清除
          </button>
        )}
      </div>

      {(notice || setting.last_probe_detail) && (
        <p className="provider-notice">{notice ?? setting.last_probe_detail}</p>
      )}
      {error && <p className="provider-error">{error}</p>}
      <ConfirmDialog
        open={confirmClearOpen}
        title="清除服务端密钥"
        description="将删除已保存的密钥；若环境变量配置了同 Provider 凭据，将自动改用环境变量。确定清除吗？"
        confirmLabel="确定清除"
        variant="danger"
        onConfirm={() => {
          setConfirmClearOpen(false);
          remove.mutate();
        }}
        onCancel={() => setConfirmClearOpen(false)}
      />
    </article>
  );
}

export function SettingsPage() {
  const [writeToken, setWriteToken] = useState(readWriteToken);
  const settings = useQuery({
    queryKey: ["provider-settings"],
    queryFn: api.getProviderSettings,
  });

  const updateToken = (value: string) => {
    setWriteToken(value);
    if (value) safeSessionSetItem(TOKEN_STORAGE_KEY, value);
    else safeSessionRemoveItem(TOKEN_STORAGE_KEY);
  };

  const writeAccessMode = settings.data?.write_access_mode ?? "settings_token_required";
  const serverCanWrite = settings.data?.can_write_settings ?? true;
  const canWrite = (() => {
    if (!settings.data) return false;
    if (!serverCanWrite || writeAccessMode === "forbidden") return false;
    if (writeAccessMode === "oidc_governance") return true;
    return writeToken.trim().length > 0;
  })();
  const encryptionConfigured = Boolean(settings.data?.encryption_configured);

  const jumpToProvider = (providerKey: string) => {
    const el = document.getElementById(`provider-card-${providerKey}`);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      const firstInput = el.querySelector<HTMLInputElement>("input[type='password']");
      firstInput?.focus({ preventScroll: true });
    }
  };

  return (
    <section className="page page-wide settings-page">
      <div className="page-heading">
        <div>
          <h1>API Key 设置</h1>
          <p>密钥只保存在服务端 PostgreSQL，界面仅显示末四位。保存后可立即用于脚本与视频工作流。</p>
        </div>
      </div>

      {settings.isPending && <div className="state-card">正在读取 provider 配置…</div>}
      {settings.isError && (
        <ErrorStateCard
          title="provider 配置读取失败"
          message={problemMessage(settings.error) ?? "请稍后重试。"}
          code={settings.error instanceof ApiProblem ? settings.error.problem.code : undefined}
          onRetry={() => void settings.refetch()}
        />
      )}

      {settings.data && !settings.data.encryption_configured && (
        <div className="settings-warning" role="alert" data-testid="encryption-missing-warning">
          <strong>保存已禁用：服务端未配置加密密钥</strong>
          <span>
            服务端尚未设置 <code>REM_CREDENTIAL_ENCRYPTION_KEY</code>，因此无法加密保存或更新任何 Provider 配置。
            请在服务端生成密钥并重启服务后刷新本页：
          </span>
          <code>python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"</code>
        </div>
      )}

      {settings.data && writeAccessMode === "forbidden" && (
        <div className="settings-warning" role="status" data-testid="settings-readonly-banner">
          <strong>只读模式</strong>
          <span>当前登录角色不具备治理写权限（需租户所有者或财务管理员），无法保存密钥或触发探活。</span>
        </div>
      )}

      {settings.data && writeAccessMode === "settings_token_required" && (
        <label className="settings-token">
          设置写入令牌
          <input
            type="password"
            value={writeToken}
            onChange={(event) => updateToken(event.target.value)}
            placeholder="输入 REM_SETTINGS_WRITE_TOKEN"
            autoComplete="off"
          />
          <small>只保存在当前浏览器会话；页面读取不需要令牌。</small>
        </label>
      )}

      {settings.data && (
        <ProviderSetupWizard
          data={settings.data}
          onJumpToProvider={jumpToProvider}
        />
      )}

      <div className="provider-grid">
        {settings.data?.providers.map((provider) => (
          <ProviderCard
            key={`${provider.provider_key}:${provider.revision ?? provider.source ?? "unset"}`}
            setting={provider}
            writeToken={writeToken}
            canWrite={canWrite}
            encryptionConfigured={encryptionConfigured}
            writeAccessMode={writeAccessMode}
          />
        ))}
      </div>
      <DiagnosticBundleSection />
    </section>
  );
}
