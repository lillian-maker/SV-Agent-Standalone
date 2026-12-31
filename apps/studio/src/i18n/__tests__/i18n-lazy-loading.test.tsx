import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, beforeEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../I18nContext";
import {
  loadLocaleMessages,
  resetLocaleCacheForTests,
  setLocaleLoaderForTests,
  type LocaleBundle,
} from "../messages";
import { useI18n } from "../useI18n";

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function Probe() {
  const { locale, setLocale, t } = useI18n();
  return (
    <div>
      <span data-testid="locale">{locale}</span>
      <span data-testid="title">{t("common.appName")}</span>
      <button type="button" onClick={() => setLocale("en-US")}>
        switch-en
      </button>
      <button type="button" onClick={() => setLocale("zh-CN")}>
        switch-zh
      </button>
    </div>
  );
}

describe("I18nProvider lazy locale loading", () => {
  beforeEach(() => {
    resetLocaleCacheForTests();
  });

  afterAll(async () => {
    resetLocaleCacheForTests();
    await loadLocaleMessages("en-US");
  });

  it("shows skeleton while initial en-US pack is loading without flashing Chinese or raw keys", async () => {
    const enBundle = await loadLocaleMessages("en-US");
    resetLocaleCacheForTests();

    const deferred = createDeferred<LocaleBundle>();
    setLocaleLoaderForTests(() => deferred.promise);

    render(
      <I18nProvider initialLocale="en-US">
        <Probe />
      </I18nProvider>,
    );

    expect(screen.getByRole("status")).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByTestId("title")).not.toBeInTheDocument();
    expect(screen.queryByText("商品短视频工作台")).not.toBeInTheDocument();
    expect(screen.queryByText("common.appName")).not.toBeInTheDocument();

    deferred.resolve(enBundle);
    await waitFor(() => expect(screen.getByTestId("title")).toHaveTextContent("Product Video Workbench"));
    expect(screen.getByTestId("locale")).toHaveTextContent("en-US");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("keeps displaying previous language while switching until new pack resolves", async () => {
    const enBundle = await loadLocaleMessages("en-US");
    resetLocaleCacheForTests();

    const deferred = createDeferred<LocaleBundle>();
    setLocaleLoaderForTests(() => deferred.promise);
    const user = userEvent.setup();

    render(
      <I18nProvider initialLocale="zh-CN">
        <Probe />
      </I18nProvider>,
    );

    expect(screen.getByTestId("title")).toHaveTextContent("商品短视频工作台");
    await user.click(screen.getByRole("button", { name: "switch-en" }));

    // Pending load: previous language stays visible with zero raw keys or blank screen.
    expect(screen.getByTestId("title")).toHaveTextContent("商品短视频工作台");
    expect(screen.getByTestId("locale")).toHaveTextContent("zh-CN");
    expect(screen.queryByText("common.appName")).not.toBeInTheDocument();

    deferred.resolve(enBundle);
    await waitFor(() => expect(screen.getByTestId("title")).toHaveTextContent("Product Video Workbench"));
    expect(screen.getByTestId("locale")).toHaveTextContent("en-US");
  });

  it("keeps current language and shows visible alert when switching pack fails, then recovers on retry", async () => {
    const enBundle = await loadLocaleMessages("en-US");
    resetLocaleCacheForTests();

    setLocaleLoaderForTests(() => Promise.reject(new Error("network failed")));
    const user = userEvent.setup();

    render(
      <I18nProvider initialLocale="zh-CN">
        <Probe />
      </I18nProvider>,
    );

    await user.click(screen.getByRole("button", { name: "switch-en" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("英文语言包加载失败，已保持当前语言，请稍后重试。");
    expect(screen.getByTestId("title")).toHaveTextContent("商品短视频工作台");
    expect(screen.getByTestId("locale")).toHaveTextContent("zh-CN");

    setLocaleLoaderForTests(() => Promise.resolve(enBundle));
    await user.click(screen.getByRole("button", { name: "switch-en" }));
    await waitFor(() => expect(screen.getByTestId("title")).toHaveTextContent("Product Video Workbench"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("falls back visibly with alert when initial en-US load fails instead of blank screen", async () => {
    setLocaleLoaderForTests(() => Promise.reject(new Error("offline")));

    render(
      <I18nProvider initialLocale="en-US">
        <Probe />
      </I18nProvider>,
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("英文语言包加载失败，已保持当前语言，请稍后重试。");
    expect(screen.getByTestId("title")).toHaveTextContent("商品短视频工作台");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
