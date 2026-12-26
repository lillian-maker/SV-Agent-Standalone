import type { EvidenceArtifactType } from "../../api/client";

export const ARTIFACT_TYPE_LABELS: Record<EvidenceArtifactType, string> = {
  reference_bundle: "参考素材包",
  decomposition_map: "内容拆解图",
  pattern_hypothesis: "爆款机制假设",
  replication_plan: "复刻计划",
  fact_map: "事实绑定图",
  replication_contract: "复刻合同",
  adaptation_package: "品牌适配包",
  media_integrity_record: "媒体完整性记录",
  replication_finding: "复刻结论",
};

export const ARTIFACT_STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  validated: "已校验",
  awaiting_approval: "等待人工决定",
  blocked: "已阻断",
  approved: "已批准",
  stale: "已失效",
  superseded: "已被新版替代",
  final_with_limits: "有限制完成",
};

export const RUN_STATE_LABELS: Record<string, string> = {
  pending: "待启动",
  planning: "规划中",
  running: "运行中",
  awaiting_input: "等待补充输入",
  awaiting_approval: "等待人工决定",
  blocked: "已阻断",
  failed: "已失败",
  stopped: "已停止",
  completed: "已完成",
  completed_with_limits: "有限制完成",
};

export const NON_EFFECT_LABELS: Record<string, string> = {
  does_not_write_postgresql: "不会写入 PostgreSQL 或推进 Task / Run。",
  does_not_decide_approvals: "不会代替人工作出批准决定。",
  does_not_advance_task_or_run: "不会推进 Task 或 Run。",
  does_not_read_filesystem_or_private_assets: "不会读取本地文件系统或私有素材库。",
  does_not_bind_external_evidence_packages:
    "不会自动绑定外部 Performance、Experiment 或 Asset 证据包。",
  does_not_infer_control_or_variant_versions:
    "不会猜测 Control / Variant，也不会把 generic ID 当成 ScriptVersion。",
  does_not_call_providers: "不会调用模型或其他供应商。",
  does_not_render_or_publish: "不会生成、渲染、上传或发布视频。",
};

export function formatTimeZh(value: string | null | undefined): string {
  if (!value) return "尚未记录";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(parsed);
}
