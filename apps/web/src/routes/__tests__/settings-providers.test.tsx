import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProviderSetting, ProviderSettingList } from "../../api/client";
import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

afterEach(() => {
  vi.unstubAllGlobals();
});

function provider(overrides: Partial<ProviderSetting>): ProviderSetting {
  return {
    provider_key: "deepseek",
    label: "DeepSeek",
    role: "Production text reasoning",
    kinds: ["text"],
    base_url: "https://api.deepseek.com/v1",
    model: "deepseek-v4-pro",
    candidate_models: ["deepseek-v4-pro"],
    configured: false,
    masked_key: null,
    source: null,
    enabled: false,
    revision: null,
    updated_at: null,
    probe_supported: true,
    probe_proof_scope: "免费 GET /models：验证凭据有效与模型列表可读。",
    manual_verification_hint: null,
    verification_status: "unconfigured",
    verified_at: null,
    last_probe_category: null,
    last_probe_detail: null,
    ...overrides,
  };
}

function makeWizard(overrides: Partial<ProviderSettingList["setup_wizard"]> = {}) {
  return {
    requirements: [
      {
        key: "text_and_video",
        title: "文本与视频主通道（TokenHub）",
        provider_key: "tokenhub",
        required_for: ["FAST", "S1", "S2", "S3", "S4", "S5"],
        optional_backup_provider_keys: ["vod"],
        status: "unconfigured" as const,
        description: "配好 TokenHub 即可解锁快速模式（FAST）。",
      },
      {
        key: "image",
        title: "关键帧与封面生图（腾讯云 VOD AIGC）",
        provider_key: "tencent_vod_aigc",
        required_for: ["S1", "S2", "S5"],
        optional_backup_provider_keys: [],
        status: "unconfigured" as const,
        description: "用于关键帧与封面图生成。",
      },
      {
        key: "voice",
        title: "视频旁白配音（腾讯云 MPS TTS）",
        provider_key: "tencent_mps",
        required_for: ["S1", "S2", "S3", "S4", "S5"],
        optional_backup_provider_keys: [],
        status: "unconfigured" as const,
        description: "用于旁白配音合成。",
      },
    ],
    scenes: [
      {
        scene_code: "FAST",
        scene_key: "fast_mode",
        label: "快速模式",
        required_providers: ["tokenhub"],
        missing_providers: ["tokenhub"],
        unverified_providers: [],
        ready: false,
      },
    ],
    fast_mode_ready: false,
    all_scenes_ready: false,
    ready_for_first_project: false,
    ...overrides,
  };
}

function fixture(overrides: Partial<ProviderSettingList> = {}): ProviderSettingList {
  return {
    providers: [
      provider({
        configured: true,
        masked_key: "****abcd",
        source: "environment",
        enabled: true,
        verification_status: "configured_unverified",
      }),
      provider({
        provider_key: "openai",
        label: "OpenAI compatible",
        role: "Fallback text and image",
        kinds: ["text", "image"],
        base_url: "https://api.openai.com/v1",
        model: "gpt-4o",
        candidate_models: ["gpt-4o", "gpt-4.1"],
      }),
    ],
    encryption_configured: true,
    write_protected: true,
    write_access_mode: "oidc_governance",
    can_write_settings: true,
    paid_calls_enabled: true,
    paid_calls_source: "env",
    live_charge_enabled: false,
    setup_wizard: makeWizard(),
    ...overrides,
  };
}

describe("provider settings", () => {
  it("reads the provider list without any login token", async () => {
    let sawAuthorization: string | null = "unset";
    server.use(
      http.get("/api/desktop/v1/settings/providers", ({ request }) => {
        sawAuthorization = request.headers.get("authorization");
        return HttpResponse.json(fixture());
      }),
    );

    render(<TestApp initialEntries={["/settings/providers"]} />);

    expect(await screen.findByText("DeepSeek")).toBeVisible();
    expect(screen.getByText("****abcd")).toBeVisible();
    expect(screen.getByTestId("setup-wizard")).toBeVisible();
    expect(sawAuthorization).toBeNull();
  });

  it("saves a new key without rendering it back", async () => {
    let saved: Record<string, unknown> | null = null;
    server.use(
      http.get("/api/desktop/v1/settings/providers", () => HttpResponse.json(fixture())),
      http.put("/api/desktop/v1/settings/providers/openai", async ({ request }) => {
        saved = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          provider({
            provider_key: "openai",
            label: "OpenAI compatible",
            kinds: ["text", "image"],
            configured: true,
            masked_key: "****1234",
            source: "database",
            enabled: true,
            revision: 1,
            verification_status: "configured_unverified",
          }),
        );
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);
    await screen.findByText("DeepSeek");

    const keyInputs = screen.getAllByLabelText("API Key");
    await user.type(keyInputs[1], "sk-secret-1234");
    await user.click(screen.getAllByRole("button", { name: "保存" })[1]);

    await waitFor(() => expect(saved).not.toBeNull());
    expect(saved).toMatchObject({ api_key: "sk-secret-1234", enabled: false });
    expect(screen.queryByDisplayValue("sk-secret-1234")).toBeNull();
  });

  it("clears a stored key only after the user confirms", async () => {
    const deletes: string[] = [];
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            providers: [
              provider({
                provider_key: "openai",
                label: "OpenAI compatible",
                kinds: ["text", "image"],
                base_url: "https://api.openai.com/v1",
                model: "gpt-4o",
                candidate_models: ["gpt-4o", "gpt-4.1"],
                configured: true,
                masked_key: "****1234",
                source: "database",
                enabled: true,
                revision: 1,
                verification_status: "configured_unverified",
              }),
            ],
          }),
        ),
      ),
      http.delete("/api/desktop/v1/settings/providers/:providerKey", ({ params }) => {
        deletes.push(String(params.providerKey));
        return HttpResponse.json({ provider_key: String(params.providerKey), deleted: true });
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);
    await screen.findByText("OpenAI compatible");

    await user.click(screen.getByRole("button", { name: "清除" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "将删除已保存的密钥；若环境变量配置了同 Provider 凭据，将自动改用环境变量。确定清除吗？",
    );
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    await waitFor(() => expect(deletes).toEqual(["openai"]));
  });

  it("keeps the stored key when the user declines the clear confirmation", async () => {
    const deletes: string[] = [];
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            providers: [
              provider({
                provider_key: "openai",
                label: "OpenAI compatible",
                kinds: ["text", "image"],
                base_url: "https://api.openai.com/v1",
                model: "gpt-4o",
                candidate_models: ["gpt-4o", "gpt-4.1"],
                configured: true,
                masked_key: "****1234",
                source: "database",
                enabled: true,
                revision: 1,
                verification_status: "configured_unverified",
              }),
            ],
          }),
        ),
      ),
      http.delete("/api/desktop/v1/settings/providers/:providerKey", ({ params }) => {
        deletes.push(String(params.providerKey));
        return HttpResponse.json({ provider_key: String(params.providerKey), deleted: true });
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);
    await screen.findByText("OpenAI compatible");

    await user.click(screen.getByRole("button", { name: "清除" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-secondary") as HTMLButtonElement);

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(deletes).toHaveLength(0);
  });

  it("distinguishes an unchanged key from a newly saved key and explains write protection", async () => {
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            write_protected: true,
            write_access_mode: "settings_token_required",
            can_write_settings: true,
          }),
        ),
      ),
      http.put("/api/desktop/v1/settings/providers/deepseek", () =>
        HttpResponse.json(
          provider({
            configured: true,
            masked_key: "****abcd",
            source: "database",
            enabled: true,
            revision: 1,
            verification_status: "configured_unverified",
          }),
        ),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);

    await screen.findByText("DeepSeek");

    expect(screen.getAllByText("已在服务端写保护；输入写入令牌后可操作。")).toHaveLength(2);
    const saveButtons = screen.getAllByRole("button", { name: "保存" });
    expect(saveButtons[0]).toBeDisabled();
    const testButtons = screen.getAllByRole("button", { name: "测试连接" });
    expect(testButtons[0]).toBeDisabled();

    await user.type(screen.getByLabelText(/^设置写入令牌/), "write-token");
    await user.click(saveButtons[0]);

    expect(await screen.findByText("已保存，密钥未改动。")).toBeVisible();

    await user.type(screen.getAllByLabelText("API Key")[0], "sk-new-1234");
    await user.click(saveButtons[0]);

    expect(await screen.findByText(/已保存新密钥（尾号 \*\*\*\*abcd）/)).toBeVisible();
    expect(screen.queryByDisplayValue("sk-new-1234")).toBeNull();
  });

  it("disables save when encryption key is missing and displays kill switch & readonly live-charge lock", async () => {
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            encryption_configured: false,
            paid_calls_enabled: false,
            paid_calls_source: "redis_override",
            live_charge_enabled: false,
            write_access_mode: "oidc_governance",
            can_write_settings: true,
          }),
        ),
      ),
    );

    render(<TestApp initialEntries={["/settings/providers"]} />);

    expect(await screen.findByTestId("encryption-missing-warning")).toBeVisible();
    expect(screen.getByTestId("paid-calls-kill-switch-banner")).toHaveTextContent(
      "PAID_CALLS_DISABLED",
    );
    expect(screen.getByTestId("live-charge-lock-banner")).toHaveTextContent(
      "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false",
    );
    // No toggle/checkbox to enable live charge or paid calls kill switch
    expect(screen.queryByRole("checkbox", { name: /LIVE_CHARGE|PAID_CALLS/i })).toBeNull();
    // Save buttons must all be disabled when encryption key is missing
    for (const btn of screen.getAllByRole("button", { name: "保存" })) {
      expect(btn).toBeDisabled();
    }
  });

  it("shows tiered wizard readiness and supports read-only forbidden mode", async () => {
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            write_access_mode: "forbidden",
            can_write_settings: false,
            setup_wizard: makeWizard({
              fast_mode_ready: true,
              all_scenes_ready: false,
              ready_for_first_project: true,
            }),
          }),
        ),
      ),
    );

    render(<TestApp initialEntries={["/settings/providers"]} />);

    expect(await screen.findByTestId("settings-readonly-banner")).toBeVisible();
    expect(screen.getByRole("link", { name: "去新建第一个项目（快速模式）" })).toHaveAttribute(
      "href",
      "/s6",
    );
    for (const btn of screen.getAllByRole("button", { name: "保存" })) {
      expect(btn).toBeDisabled();
    }
    expect(screen.queryByLabelText(/^设置写入令牌/)).toBeNull();
  });

  it("renders probe button for image/video/voice providers and shows cooldown errors", async () => {
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json(
          fixture({
            providers: [
              provider({
                provider_key: "tencent_vod_aigc",
                label: "Tencent Cloud VOD AIGC",
                kinds: ["image"],
                configured: true,
                masked_key: "****4321",
                source: "database",
                enabled: true,
                revision: 1,
                verification_status: "configured_unverified",
              }),
            ],
          }),
        ),
      ),
      http.post("/api/desktop/v1/settings/providers/tencent_vod_aigc/test", () =>
        HttpResponse.json(
          {
            type: "/problems/provider_rate_limited",
            title: "Provider test rate limited",
            status: 429,
            detail: "探活请求过于频繁，请在 8 秒后再试。",
            code: "PROVIDER_RATE_LIMITED",
            request_id: "req-1",
          },
          { status: 429 },
        ),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);

    await screen.findByText("Tencent Cloud VOD AIGC");
    await user.click(screen.getByRole("button", { name: "测试连接" }));
    expect(await screen.findByText("探活请求过于频繁，请在 8 秒后再试。")).toBeVisible();
  });
});
