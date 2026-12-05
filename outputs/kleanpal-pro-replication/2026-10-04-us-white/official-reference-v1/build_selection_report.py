import hashlib
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_bytes())


def unpack(name):
    receipt = load(name)
    if receipt.get("http_status") != 200 or receipt.get("finish_reason") != "stop":
        raise ValueError("review_incomplete")
    return receipt, json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", receipt["answer"].strip()))


def main():
    discovery = load("gallery-discovery.json")
    assets = load("download-manifest.json")
    extracts = load("detail-extracts-manifest.json")
    gallery_receipt, gallery_review = unpack("gallery-review-receipt.json")
    video_receipt, video_review = unpack("video-review-receipt.json")
    detail_receipt, detail_review = unpack("detail-review/gallery-review-receipt.json")
    by_id = {a["id"]: a for a in assets["assets"] + extracts["assets"]}
    for asset in by_id.values():
        if hashlib.sha256((ROOT / asset["file"]).read_bytes()).hexdigest() != asset["sha256"]:
            raise ValueError("asset_digest_changed")
    variant = next(v for v in discovery["variants"] if v["id"] == 44190972772550)
    if variant["sku"] != "BS003-GW10NB-A" or variant["id"] not in variant["featured_image"]["variant_ids"]:
        raise ValueError("variant_binding_mismatch")
    def refs(ids):
        return [{"id": key, "file": by_id[key]["file"], "sha256": by_id[key]["sha256"],
                 "time_s": by_id[key].get("time_s"), "pdf_page": by_id[key].get("pdf_page")} for key in ids]
    mapped = [
        {"shot": "S02", "purpose": "清水箱加水与排水安装", "references": refs(["W00", "V07", "V09", "W08", "M06"]),
         "coverage": "实机视频帧覆盖水箱、挂载状态与已连接软管；官方手册覆盖接口示意。",
         "limits": "裸接口未有清晰实物照；不能用图解推定隐藏零件尺寸或插头内部形制。"},
        {"shot": "S03", "purpose": "专用清洁片投放的操作约束", "references": refs(["V11", "M10"]),
         "coverage": "V11提供上层篮架视图，M10提供专用清洁片放入bottle compartment的文字与示意。",
         "limits": "所抽取视频帧没有证实清洁片落入位置的完整动作；不能仅凭字幕断言已投放，也不能编造独立抽屉、翻盖盒或专用槽。手册是图示而非实物照。"},
        {"shot": "S04", "purpose": "倒扣奶瓶与拆分配件装载", "references": refs(["V02", "V03", "V04", "V11", "M08"]),
         "coverage": "实机开盖、下层奶瓶与上层篮架，辅以官方标准摆放图。",
         "limits": "奶瓶和手遮挡了部分喷臂；看到四瓶不是新的容量审批。视频没有可读SKU铭牌，需按W00外观基准核对目标输出。"},
        {"shot": "S05", "purpose": "合盖与控制面板启动", "references": refs(["V10", "V12", "M06"]),
         "coverage": "盖体、把手、操作面板及官方按钮布局。",
         "limits": "模式名称和数码屏为真实可见硬件文字，不能擅改按钮；本片不以小字或计时画面宣传被排除的功能/时长。静帧不能确定整个触控动作先后。"},
        {"shot": "S08", "purpose": "准确White外观与产品身份收尾", "references": refs(["W00"]),
         "coverage": "官网White变体直接绑定的完整前侧方主图，模型审阅未发现额外销量/奖项徽标。",
         "limits": "商品图包含真实面板字样；精修渲染图没有视频实机上的Caution贴纸，不能据此删除目标机警告标签或宣称与实物逐像素一致。"},
    ]
    report = {
        "artifact_type": "official_product_reference_inventory",
        "state": "reference_research_delivered_reuse_gate_separate",
        "source_page": discovery["source_url"],
        "instructions_page": "https://momcozy.com/pages/kleanpal-pro-baby-bottle-washer-instructions",
        "exact_target": {"name": "Momcozy KleanPal Pro", "model": "BS03", "market": "US", "variant": "White", "sku": variant["sku"]},
        "binding_evidence": {"source": "page data-pdp-variants and data-variant-media JSON", "featured_image_variant_ids": variant["featured_image"]["variant_ids"],
                             "white_gallery_group": discovery["gallery"][str(variant["id"])], "primary_reference": refs(["W00"])[0],
                             "meaning": "SKU-to-gallery binding verified from official page; no assertion that all video hardware variants match the SKU."},
        "counts": {"official_gallery_images": 12, "variant_bound_images": 9, "family_only_images": 3,
                   "official_product_videos": 1, "original_video_frames": 12, "official_manual_diagram_pages": 5,
                   "selected_reference_board_items": 8},
        "primary_image_properties": {"file": by_id["W00"]["file"], "dimensions": by_id["W00"]["dimensions"],
                                     "actual_format": by_id["W00"]["format"], "promotional_badge": "none_reported_by_two_model_reviews",
                                     "sku_binding": "direct_featured_image", "generation_rights": "not_established"},
        "shot_mapping": mapped,
        "visual_review_evidence": {"method": "gemini-3.8-flash_model_observation", "direct_assistant_visual_access": "unavailable",
                                   "gallery": "gallery-review-receipt.json", "video": "video-review-receipt.json",
                                   "specific_original_frames": "detail-review/gallery-review-receipt.json",
                                   "independent_human_review": "not_performed"},
        "corrected_model_interpretations": [
            "Prefer W00 for exact White identity, even though gallery model summary preferred family-only D09 aesthetically.",
            "The full-video model's broad 17–24s water-tank interval includes a child-only shot at V06=20s; exclude V06 from hardware material.",
            "A connected hose in V09/W08 is not a bare drain socket photograph; M06 is the only selected uncovered-port representation and is a drawing.",
            "V11=26s and its detergent subtitle do not prove a tablet-release action or dedicated dispenser. M10 is the specific instruction source.",
            "Exact numbers, awards, No.1, 55-minute claims and 99.9%/water-saving slogans in images/video are not imported into confirmed product facts.",
            "The reason a product rendering lacks a warning label is not established; do not adopt the model's explanation about commercial retouching as fact.",
            "Apparent structural matches do not establish common mould, exact historical variant or geometrically measured equality."
        ],
        "excluded_sources": {"W01": "sales-ranking_badge", "W02": "people_and_marketing_scene_not_target_actor", "W03": "awards_and_marketing_only",
                             "W04": "use_only_for_research_not_photoreal_hardware_input", "W05": "transparent-body_cutaway_not_real_shell",
                             "W06": "accessory_advertising_not_main_machine", "W07": "mode_and_duration_marketing_layers",
                             "D01": "people_and_family-only_identity", "D07": "family-only_composite_less_specific_than_W08", "D09": "no_direct_current_White_variant_binding",
                             "V06": "child_only_no_device", "video_34_to_63s": "substantial_rendered_efficacy_animations_do_not_reuse_as_real_operation"},
        "source_use": {"lookup_and_local_download": "explicit_user_request", "model_inspection": "continuation_of_authorized_official_material_analysis",
                       "generation_input_use": "not_established", "editing_or_embedding_into_final_video": "not_established",
                       "commercial_use": "not_established", "publication": "not_authorized",
                       "existing_website_terms": "../product/terms-observation.json", "source_text_or_marks_removed": False,
                       "new_product_generation_requests": 0, "product_facts_created_or_changed": 0},
        "video_tutorial_lookup": {"source": "official instructions embedded YouTube link", "embed_id": "RcqFEmv7MM0",
                                  "verification": "metadata_lookup_failed_no_video_download", "reason": "local_yt_dlp_config_incompatibility_then_remote_page_reload_error",
                                  "alternative_completed": "73.130667-second original MP4 from the product gallery"},
        "generation_remaining_gates": ["permission for using selected source assets in Tencent generation/editing and intended distribution",
                                       "per-shot input preparation without copying people or marketing labels",
                                       "target geometry/assembly QA against W00 and instruction evidence"],
        "next_action": "Do not ask the user to find files again. The local selection is ready to reference by ID. Resolve permission scope separately, then prepare the five product-shot inputs without silently importing marketing claims."
    }
    report["inspection_usage"] = {"model_calls": 3, "tokens": {k: sum(r["usage"][k] for r in (gallery_receipt, video_receipt, detail_receipt))
                                                               for k in ("prompt_tokens", "completion_tokens", "total_tokens")}, "monetary_cost": "unknown"}
    with (ROOT / "reference-selection-report.json").open("x") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(json.dumps({"state": report["state"], "counts": report["counts"], "covered_shots": [x["shot"] for x in mapped],
                      "generation_rights": report["source_use"]["generation_input_use"], "inspection_usage": report["inspection_usage"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
