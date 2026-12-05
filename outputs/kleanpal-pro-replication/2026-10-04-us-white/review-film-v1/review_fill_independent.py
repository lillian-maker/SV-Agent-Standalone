import base64
import hashlib
import io
import json
import pathlib
import sys

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent
sys.path.insert(0, str(WORK / "product-production-v3"))
import review_product as review


def make_request(shot, kind):
    prompt = "Independently inspect these images. One is the actual assembled film frame; one is the corresponding original generated keyframe, followed by official product references. Ignore the film's labels as evidence. Trace the jug's visible water stream to its receiving vessel. Identify the MAIN washing cavity and lid separately from the removable external clean-water tank. Is the stream going into the proper separate tank or into the washing cavity? Also evaluate hand/arm integrity, the tank cap/opening, missing component/warning details and uncertainty due to occlusion. Return JSON with stream_destination (external_clean_water_tank/main_washing_cavity/uncertain), main_lid_state (closed/open/uncertain), geometry_evidence, hand_anatomy_defects, omitted_reference_details, assembled_frame_matches_original, verdict (proper_fill_pose/wrong_fill_pose/uncertain), limitations. Use Chinese descriptions. No guessing from expected task, no rightsholder/product efficacy approval or private reasoning."
    specs = [("actual film frame", ROOT / "S02-film-frame.png"), ("original generated S02", WORK / "product-production-v3/S02-keyframe.png"), ("official full device", WORK / "official-reference-v1/W00-official.jpg"), ("official removable tank", WORK / "official-reference-v1/V07-21.5s.jpg"), ("official rear view", WORK / "official-reference-v1/V09-24.0s.jpg")]
    content=[{"type":"text","text":prompt}]
    refs=[]
    for label,path in specs:
        raw=path.read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            image=image.convert("RGB")
            image.thumbnail((1800,1800))
            buffer=io.BytesIO()
            image.save(buffer,"JPEG",quality=94)
        refs.append({"label":label,"sha256":hashlib.sha256(raw).hexdigest()})
        content.extend([{"type":"text","text":label},{"type":"image_url","image_url":{"url":"data:image/jpeg;base64,"+base64.b64encode(buffer.getvalue()).decode()}}])
    body=json.dumps({"model":"gpt-6-astra","messages":[{"role":"user","content":content}],"max_tokens":2500,"stream":False},separators=(",",":")).encode()
    return body,{"shot":"S02-independent","kind":"image","sources":refs,"model":"gpt-6-astra","request_sha256":hashlib.sha256(body).hexdigest(),"request_bytes":len(body),"runner_sha256":hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}

review.ROOT=ROOT
review.FOCUS={"S02-independent":""}
review.make_request=make_request
if __name__=="__main__":
    review.main()
