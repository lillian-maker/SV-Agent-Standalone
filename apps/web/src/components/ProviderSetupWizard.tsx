import { Link } from "react-router-dom";

import type { ProviderSettingList } from "../api/client";

type VerificationStatus = "unconfigured" | "configured_unverified" | "verified";

const STATUS_LABELS: Record<VerificationStatus, string> = {
  unconfigured: "未配置",
  configured_unverified: "已配置未验证",
  verified: "已验证",
};

const PAID_CALLS_SOURCE_LABELS: Record<string, string> = {
  env: "环境变量",
  redis_override: "运维实时覆盖",
  redis_override_invalid: "运维覆盖异常（按关闭保护）",
  env_fallback: "环境变量回退",
};

export function ProviderSetupWizard({
  data,
  onJumpToProvider,
}: {
  data: ProviderSettingList;
  onJumpToProvider: (providerKey: string) => void;
}) {
  const wizard = data.setup_wizard;
  const sourceKey = data.paid_calls_source ?? "env";
  const sourceLabel = PAID_CALLS_SOURCE_LABELS[sourceKey] ?? sourceKey;

  return (
    <section
      className="setup-wizard"
      aria-label="最小可用配置向导"
      data-testid="setup-wizard"
    >
      {!data.paid_calls_enabled && (
        <div
          className="wizard-alert wizard-alert-error"
          role="alert"
          data-testid="paid-calls-kill-switch-banner"
        >
          <strong>全局付费调用已急停（PAID_CALLS_DISABLED）</strong>
          <p>
            当前系统处于付费调用急停保护状态（来源：{sourceLabel}），新建的外部模型生成调用将被阻断。
            此状态由运维侧控制，本页面仅作只读展示，不提供开关。
          </p>
        </div>
      )}

      {!data.live_charge_enabled && (
        <div className="wizard-notice" role="status" data-testid="live-charge-lock-banner">
          <span>
            计量保护：当前为<strong>合成价卡计量模式</strong>（未启用真实扣费），
            <code>REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false</code>（只读锁定，不支持在此开启）。
          </span>
        </div>
      )}

      <div className="setup-wizard-header">
        <div>
          <h2>最小可用配置向导</h2>
          <p>
            状态完全来自服务端真实配置与免费探活结果，不在浏览器本地记录“已完成”。
            按当前运行路由，配好 TokenHub 即可启动快速模式（FAST）；补齐生图与配音后可跑通 S1–S5 全部场景。
          </p>
        </div>
        <div className="setup-wizard-cta">
          {wizard.all_scenes_ready ? (
            <Link className="button button-primary" to="/video-projects">
              去新建第一个项目
            </Link>
          ) : wizard.fast_mode_ready ? (
            <Link className="button button-primary" to="/s6">
              去新建第一个项目（快速模式）
            </Link>
          ) : (
            <span className="wizard-pending-pill">
              完成下方配置并验证后解锁新建项目入口
            </span>
          )}
        </div>
      </div>

      {wizard.fast_mode_ready && !wizard.all_scenes_ready && (
        <p className="wizard-tier-hint">
          快速模式（FAST）已就绪，可立即体验出片。若要跑通 S1–S5 完整流水线，请继续完成其余未验证项。
        </p>
      )}

      <ol className="wizard-steps">
        {wizard.requirements.map((item, index) => (
          <li
            key={item.key}
            className={`wizard-step wizard-step-${item.status}`}
            data-testid={`wizard-req-${item.provider_key}`}
          >
            <div className="wizard-step-head">
              <span className="wizard-step-index">{index + 1}</span>
              <div>
                <strong>{item.title}</strong>
                <p>{item.description}</p>
              </div>
              <span
                className={`provider-verify-badge provider-verify-${item.status}`}
                data-status={item.status}
              >
                {STATUS_LABELS[item.status]}
              </span>
            </div>
            <div className="wizard-step-meta">
              <span>用于场景：{item.required_for.join(" / ")}</span>
              {item.optional_backup_provider_keys && item.optional_backup_provider_keys.length > 0 && (
                <span>可选主路由备份：{item.optional_backup_provider_keys.join("、")}</span>
              )}
              <button
                type="button"
                className="button button-secondary wizard-jump-btn"
                onClick={() => onJumpToProvider(item.provider_key)}
              >
                前往配置
              </button>
            </div>
          </li>
        ))}
      </ol>

      <div className="wizard-scenes" aria-label="各场景就绪状态">
        {wizard.scenes.map((scene) => (
          <div
            key={scene.scene_key}
            className={scene.ready ? "wizard-scene wizard-scene-ready" : "wizard-scene"}
          >
            <strong>
              {scene.scene_code} · {scene.label}
            </strong>
            <span>{scene.ready ? "已就绪" : "待配置或验证"}</span>
          </div>
        ))}
      </div>
    </section>
  );
}
