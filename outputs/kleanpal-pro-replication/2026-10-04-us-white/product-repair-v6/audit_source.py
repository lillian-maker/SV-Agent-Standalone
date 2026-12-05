import base64
import hashlib
import io
import json
import pathlib
import sys

from PIL import Image

ROOT=pathlib.Path(__file__).resolve().parent
WORK=ROOT.parent
sys.path.insert(0,str(WORK/"product-production-v5"))
import review_product as review

PROMPT="""Resolve a narrow operating-reference question BEFORE creating new media. The video is an exact 4-second excerpt from an official product video, covering original seconds 24.5-28.5. Still M10 is the official manual tablet instruction. M06 is the control legend; V12 is the real control close-up. Inspect what they actually show; do not infer from product marketing or from previous generated pictures. Return Chinese JSON with tablet {manual_exact_words, actual_visible_hand_and_tablet_position_in_diagram, video_tablet_release_visible, video_observed_landing_if_any, contact_surface_if_identifiable, uncertainty, drawing_not_photo_limit}, start_control {actual_symbol, location_relative_to_other_buttons_and_display, number_in_manual, uncertainty}, forbidden_to_invent (array). In particular, distinguish upper ACCESSORY BASKET/mesh from lower rotating spray hub. If actual landing is hidden, say unobservable; do not invent a compartment floor, slot or drawer. Is the basket itself supported normally by the machine? Keep source-time indexing separate from excerpt-time indexing. No rights or physical efficacy approval; no reasoning trace."""

def make_request(shot,kind):
    items=[("official video excerpt",ROOT/"source-tablet-controls.mp4","video"),("M10 tablet instruction",WORK/"official-reference-v1/M10-manual-page.png","image"),("M06 control legend",WORK/"official-reference-v1/M06-manual-page.png","image"),("V12 physical control panel",WORK/"official-reference-v1/V12-27.0s.jpg","image")]
    refs=[];content=[{"type":"text","text":PROMPT}]
    for label,path,mode in items:
        data=path.read_bytes();refs.append({"label":label,"sha256":hashlib.sha256(data).hexdigest()})
        if mode=="image":
            with Image.open(io.BytesIO(data)) as im:
                im=im.convert("RGB");im.thumbnail((1800,1800));b=io.BytesIO();im.save(b,"JPEG",quality=94);data=b.getvalue()
        content.append({"type":"text","text":label})
        if mode=="image":content.append({"type":"image_url","image_url":{"url":"data:image/jpeg;base64,"+base64.b64encode(data).decode()}})
        else:content.append({"type":"video_url","video_url":{"url":"data:video/mp4;base64,"+base64.b64encode(data).decode()}})
    body=json.dumps({"model":"gemini-3.8-flash","messages":[{"role":"user","content":content}],"max_tokens":2800,"stream":False},separators=(",",":")).encode()
    return body,{"kind":kind,"shot":shot,"sources":refs,"request_bytes":len(body),"request_sha256":hashlib.sha256(body).hexdigest(),"runner_sha256":hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}

review.ROOT=ROOT
review.FOCUS={"source-audit":""}
review.make_request=make_request
if __name__=="__main__":review.main()
