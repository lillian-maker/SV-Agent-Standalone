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
import {
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../features/operationRecovery";

const KIND_LABELS: Record<ProviderKind, string> = {
  text: "文本",
  image: "图片",
  video: "视频",
  voice: "配音",
  music: "音乐",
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
}: {
  setting: ProviderSetting;
  writeToken: string;
  canWrite: boolean;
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
          ? `已保存新密钥（尾号 ${result.masked_key ?? "···"}）。`
          : "已保存，密钥未改动。",
      );
      await queryClient.invalidateQueries({ queryKey: ["provider-settings"] });
    },
  });

  const test = useMutation({
    mutationFn: () =>
      api.testProviderSetting(setting.provider_key, writeToken || undefined),
    onSuccess: (result) => setNotice(result.detail),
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

  const supportsTest =
    setting.kinds.includes("text") || setting.provider_key === "tencent_mps";
  const error = problemMessage(save.error ?? test.error ?? remove.error);
  const pending = save.isPending || test.isPending || remove.isPending;

  return (
    <article className="provider-card">
      <header>
        <div>
          <h2>{setting.label}</h2>
          <p>{setting.kinds.map((kind) => KIND_LABELS[kind]).join(" · ")} · {setting.role}</p>
        </div>
        <span className={setting.configured ? "provider-state provider-state-on" : "provider-state"}>
          {setting.configured
            ? setting.source === "environment"
              ? "环境变量"
              : "已配置"
            : "未配置"}
        </span>
      </header>

      {setting.configured && (
        <p className="provider-masked">
          当前密钥 <code>{setting.masked_key}</code>
          {setting.revision !== null ? ` · 版本 ${setting.revision}` : ""}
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

      {!canWrite && (
        <p className="provider-hint">已在服务端写保护；输入写入令牌后可操作。</p>
      )}

      <div className="provider-actions">
        <button
          className="button button-primary"
          type="button"
          onClick={() => save.mutate()}
          disabled={!canWrite || pending}
        >
          {save.isPending ? "保存中…" : "保存"}
        </button>
        {supportsTest && (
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

      {notice && <p className="provider-notice">{notice}</p>}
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

  const canWrite = !settings.data?.write_protected || writeToken.trim().length > 0;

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
        <div className="state-card state-error">
          provider 配置读取失败：{problemMessage(settings.error)}
        </div>
      )}

      {settings.data && !settings.data.encryption_configured && (
        <div className="settings-warning">
          服务端尚未设置 <code>REM_CREDENTIAL_ENCRYPTION_KEY</code>，因此无法保存密钥。
          生成方式：<code>python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"</code>
        </div>
      )}

      {settings.data?.write_protected && (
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

      <div className="provider-grid">
        {settings.data?.providers.map((provider) => (
          <ProviderCard
            key={`${provider.provider_key}:${provider.revision ?? provider.source ?? "unset"}`}
            setting={provider}
            writeToken={writeToken}
            canWrite={canWrite}
          />
        ))}
      </div>
      <DiagnosticBundleSection />
    </section>
  );
}
