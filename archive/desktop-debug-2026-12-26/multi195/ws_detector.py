"""RGB888 sensor contours. Coordinates always refer to the full sensor."""
import cv2 as cv
import numpy as np


def footprint(c, ox, oy):
    # A rectangular prism viewed obliquely has two short, opposite
    # side edges. The smaller face is farther from the camera.
    hull = cv.convexHull(c)
    perimeter = cv.arcLength(hull, True)
    for eps in (.009, .013, .017, .021, .026):
        a = cv.approxPolyDP(hull, eps*perimeter, True).reshape(-1,2).astype(float)
        if len(a) != 6:
            continue
        v = np.roll(a,-1,axis=0)-a
        lengths = np.linalg.norm(v,axis=1)
        i,j = sorted(np.argsort(lengths)[:2])
        if j-i != 3 or lengths[j] == 0 or lengths[i] == 0:
            continue
        if max(lengths[i],lengths[j]) > .55*sorted(lengths)[2]:
            continue
        if v[i] @ v[j] > -.78*lengths[i]*lengths[j]:
            continue
        b = np.roll(a,-i,axis=0)
        faces = [b[1:4], b[[4,5,0]]]
        faces.sort(key=lambda f: np.linalg.norm(f[0]-f[2]))
        small,large = faces
        ratio = np.linalg.norm(small[0]-small[2])/np.linalg.norm(large[0]-large[2])
        if not .65 < ratio < .97:
            continue
        if any(abs((u-w) @ (z-w)) > .45*np.linalg.norm(u-w)*np.linalg.norm(z-w)
               for u,w,z in faces):
            continue
        return (small[[0,2]] + [ox,oy]).tolist()
    return None


class Detector:
    def __init__(self, cfg, region):
        self.cfg = cfg
        roi, polygon = region
        self.x, self.y, self.w, self.h = roi or [0, 0, cfg["width"], cfg["height"]]
        self.mask = np.full((self.h, self.w), 255, np.uint8)
        if polygon:
            # Exact integer scan conversion, including edges of the concave notch.
            y, x = np.ogrid[self.y:self.y+self.h, self.x:self.x+self.w]
            inside = np.zeros(self.mask.shape, bool)
            edge = inside.copy()
            a, b = polygon[-1]
            for u, v in polygon:
                cross = (x-a)*(v-b) - (y-b)*(u-a)
                edge |= ((cross == 0) & (x >= min(a,u)) & (x <= max(a,u))
                         & (y >= min(b,v)) & (y <= max(b,v)))
                inside ^= ((b > y) != (v > y)) & ((cross < 0) == (v > b))
                a, b = u, v
            self.mask[~(inside | edge)] = 0

    def detect(self, frame):
        rgb = frame[self.y:self.y+self.h, self.x:self.x+self.w]
        r, g, b = cv.split(rgb)
        red = cv.bitwise_and(cv.inRange(cv.subtract(r,g), 42, 255), cv.inRange(r,130,255))
        blue = cv.inRange(cv.subtract(b,g), 40, 255)
        black = cv.inRange(rgb, (0,0,0), (107,107,109))
        blocks, boxes = [], []
        for color, binary in (("red",red), ("blue",blue), ("black",black)):
            binary = cv.bitwise_and(binary, self.mask)
            binary = cv.morphologyEx(binary, cv.MORPH_CLOSE, None)
            contours = cv.findContours(cv.bitwise_and(binary,self.mask),
                                       cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]
            for c in contours:
                area = cv.contourArea(c)
                if area < self.cfg.get("area_threshold",500):
                    continue
                x,y,w,h = cv.boundingRect(c)
                short,long = sorted(cv.minAreaRect(c)[1])
                if short < 15:
                    continue
                ratio = long/short
                fill = area/(long*short)
                perimeter = cv.arcLength(c,True)
                circ = 4*np.pi*area/perimeter**2
                corners = len(cv.approxPolyDP(c,0.035*perimeter,True))
                m = cv.moments(c)
                cx,cy = m["m10"]/area,m["m01"]/area
                if not self.mask[round(cy),round(cx)]:
                    continue
                cx,cy = cx+self.x,cy+self.y
                x,y = x+self.x,y+self.y
                stats = dict(aspect_ratio=round(ratio,3),fill=round(fill,3),
                             circularity=round(circ,3),vertices=corners)
                if 3500 <= area <= 16500 and ratio < 1.8 and fill > .62 and circ > .32:
                    boxes.append(dict(color=color,shape="box",**{"class":"container"},
                                      bbox=[x,y,w,h],pixel_center=[round(cx,1),round(cy,1)],
                                      base_diagonal=footprint(c,self.x,self.y),area_px=int(area),graspable=False,**stats))
                elif (w*h <= self.cfg.get("max_area",2200) and ratio < 2.35
                      and fill > .65 and circ > .48):
                    blocks.append(dict(color=color,x=x,y=y,w=w,h=h,cx=cx,cy=cy,
                                       pixels=int(area),**stats))
        # Suppress dark edges and contents of a bin, even across color masks.
        def overlaps(item, box):
            x,y,w,h = box["bbox"]
            return (item["x"] < x+w and item["x"]+item["w"] > x and
                    item["y"] < y+h and item["y"]+item["h"] > y)
        boxes.sort(key=lambda box: box["area_px"], reverse=True)
        unique = []
        for box in boxes:
            x,y,w,h = box["bbox"]
            # Only merge nested contours. Adjacent bins may have overlapping bounds.
            if not any(ox <= x and oy <= y and x+w <= ox+ow and y+h <= oy+oh
                       for ox,oy,ow,oh in (other["bbox"] for other in unique)):
                unique.append(box)
        # A deep blue block can also pass the dark mask. Suppress the
        # duplicate only when most of the smaller rectangle is shared.
        def duplicate(a, b):
            def span(axis, size):
                return max(0, min(a[axis]+a[size], b[axis]+b[size]) - max(a[axis], b[axis]))
            common = span("x", "w") * span("y", "h")
            return common >= .75 * min(a["w"]*a["h"], b["w"]*b["h"])
        visible = [i for i in blocks if not any(overlaps(i,b) for b in unique)]
        colored = [i for i in visible if i["color"] != "black"]
        return [i for i in visible if i["color"] != "black"
                or not any(duplicate(i, j) for j in colored)], unique

