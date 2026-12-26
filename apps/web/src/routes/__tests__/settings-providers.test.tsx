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
    write_protected: false,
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
        HttpResponse.json(fixture({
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
            }),
          ],
        })),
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
        HttpResponse.json(fixture({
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
            }),
          ],
        })),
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
      http.get("/api/desktop/v1/settings/providers", () => HttpResponse.json(fixture({ write_protected: true }))),
      http.put("/api/desktop/v1/settings/providers/deepseek", () =>
        HttpResponse.json(
          provider({
            configured: true,
            masked_key: "****abcd",
            source: "database",
            enabled: true,
            revision: 1,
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

    await user.type(
      screen.getByLabelText(/^设置写入令牌/),
      "write-token",
    );
    await user.click(saveButtons[0]);

    expect(await screen.findByText("已保存，密钥未改动。")).toBeVisible();

    await user.type(screen.getAllByLabelText("API Key")[0], "sk-new-1234");
    await user.click(saveButtons[0]);

    expect(await screen.findByText("已保存新密钥（尾号 ****abcd）。")).toBeVisible();
    expect(screen.queryByDisplayValue("sk-new-1234")).toBeNull();
  });
});
