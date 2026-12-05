import datetime
import hashlib
import io
import json
import pathlib
import urllib.parse
import urllib.request

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent


def main():
    discovery_bytes = (ROOT / "gallery-discovery.json").read_bytes()
    discovery = json.loads(discovery_bytes)
    white = next(v for v in discovery["variants"] if v["id"] == 44190972772550)
    assert white["sku"] == "BS003-GW10NB-A" and white["title"] == "White"
    assert white["id"] in white["featured_image"]["variant_ids"]
    group_number = discovery["gallery"][str(white["id"])]
    group = discovery["gallery"]["_groups"][group_number]
    candidates = [("W00", white["featured_image"]["src"], "variant_featured_image", "exact_variant_featured_image_binding")]
    candidates += [(f"W{i+1:02d}", item["src"], "white_variant_gallery", "explicit_variant_gallery_group") for i, item in enumerate(group["product"])]
    older = discovery["gallery"]["__default__"]["product"]
    for index in (1, 7, 9):
        item = older[index]
        candidates.append((f"D{index:02d}", item["src"], "default_product_gallery", "product_family_only_not_variant_proof"))
    if (ROOT / "download-manifest.json").exists():
        raise ValueError("existing_capture_preserved")
    records = []
    for code, src, source_class, binding in candidates:
        url = urllib.parse.urljoin(discovery["source_url"], src)
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname != "momcozy.com" or not parts.path.startswith("/cdn/shop/files/"):
            raise ValueError("source_not_official_image")
        record = {"id": code, "source_url": url, "source_class": source_class, "identity_binding": binding,
                  "variant_id": white["id"] if code.startswith("W") else None,
                  "source_page": discovery["source_url"], "retrieved_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        try:
            with urllib.request.urlopen(url, timeout=25) as response:
                raw = response.read(16000001)
                mime = response.headers.get("Content-Type")
                final_url = response.url
            if len(raw) > 16000000 or urllib.parse.urlsplit(final_url).hostname not in {"momcozy.com", "cdn.shopify.com"}:
                raise ValueError("image_size_or_redirect_limit")
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
                extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[im.format]
                record.update(format=im.format, dimensions=list(im.size))
            path = ROOT / f"{code}-official.{extension}"
            with path.open("xb") as output:
                output.write(raw)
            record.update(state="downloaded", file=path.name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), http_content_type=mime)
        except Exception as error:
            record.update(state="download_failed", error_type=type(error).__name__)
        records.append(record)
    manifest = {"schema": "official_reference_capture.v1", "variant": {"name":white["title"], "sku":white["sku"]},
                "gallery_discovery_sha256": hashlib.sha256(discovery_bytes).hexdigest(), "assets": records,
                "intended_use": "local_source_and_identity_review", "generation_input_permission": "not_established",
                "commercial_license": "not_established", "source_markings_removed": False}
    with (ROOT / "download-manifest.json").open("x") as output:
        json.dump(manifest, output, ensure_ascii=False, indent=2)
    print(json.dumps({"variant":manifest["variant"], "assets":[{k:v for k,v in item.items() if k not in ("source_url","source_page","variant_id")} for item in records]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
