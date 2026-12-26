from pathlib import Path
import json,statistics
rows=json.loads(Path('coord_before.json').read_bytes())
points=[a['containers'][0]['pixel_center'] for a in rows]
cfg=json.loads(Path('coord_old_config.json').read_bytes())
cfg['workspace_cm']['y_max']=21
cfg['box_reference_cm']={'red':{'pixel':list(map(statistics.median,zip(*points))),'desk_cm':[15,15],'max_distance_px':100}}
Path('coord_config.json').write_bytes(json.dumps(cfg,ensure_ascii=False,indent=2).encode())
src=Path('coord_old_main.py').read_text(encoding='utf8')
src=src.replace('b["y_cm"] <= 16','b["y_cm"] <= 21')
src=src.replace('def locate_boxes(boxes, h, settings=None):','def locate_boxes(boxes, h, settings=None, references=None):').replace('"radius_cm", "nominal_desk_cm"','"radius_cm", "nominal_desk_cm", "reference_error"')
src=src.replace('        box.update(x_cm=', '''        # Translate the whole box frame. A change of origin cannot change clearance.
        radius = max(math.dist(p, pt) for p in (nominal, center) for pt in corners)
        ref = (references or {}).get(box["color"])
        if ref:
            anchor = apply_homography(h, *ref["pixel"])
            center = tuple(t + (p - a) for t, p, a in zip(ref["desk_cm"], nominal, anchor))
            if math.dist(box["pixel_center"], ref["pixel"]) > ref["max_distance_px"]:
                box["reference_error"] = "超出盒子单点校正范围，坐标仅供参考"
        box.update(x_cm=''')
src=src.replace('''math.ceil(max(math.dist(p, pt) for p in (nominal, center)
                                           for pt in corners)*10)''','math.ceil(radius*10)')
src=src.replace('    b = boxes[0]','    b = boxes[0]\n    if b.get("reference_error"):\n        return b["reference_error"]')
src=src.replace('config.get("box_offsets_cm"))','config.get("box_offsets_cm"),\n                         config.get("box_reference_cm"))')
src=src.replace('        img.draw_string(x+3, y+4, box["color"]+" box", image_module.COLOR_GREEN, 1)','''        label = box["color"] + " box"
        if "x_cm" in box:
            label += " ({:.1f},{:.1f})".format(box["x_cm"], box["y_cm"])
            if box_error([box]):
                label += " !"
        img.draw_string(max(0, min(x+3, img.width()-len(label)*10)), y+4, label, image_module.COLOR_GREEN, 1)''')
Path('coord_main.py').write_bytes(src.replace('\n','\r\n').encode())
