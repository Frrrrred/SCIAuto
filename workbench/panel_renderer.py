"""Offline renderer for versioned two-panel Python plotting programs. Reads JSON on stdin."""
from decimal import Decimal
from html import escape
import json
import sys


def project(values, low, high):
    first, last = min(values), max(values)
    if first == last:
        return [(low + high) / 2] * len(values)
    return [low + (x - first) * (high - low) / (last - first) for x in values]


CORNERS={"upper-left":(48,52),"upper-right":(166,52),"lower-left":(48,217),"lower-right":(166,217)}

def legend_offset(panel,corner):
    x,y=CORNERS[corner]
    return x+(320 if panel=="B" else 0),y

def transform(xy):
    return f"translate({xy[0]} {xy[1]})"


class Drawing:
    def __init__(self, values):
        self.values = values
        self.panels = {}
        self.sizes = {}
        self.legends = {}

    def panel(self, name, series):
        self.panels[name] = series

    def axis(self, panel, direction, size):
        self.sizes[(panel, direction)] = size

    def legend(self,panel,series,label,position):
        self.legends[panel]=(series,label,position)

    def series_art(self,name,points):
        series,label,corner=self.legends[name]
        key=f"{name}-{series}"
        vertices=" ".join(f"{x:.5f},{y:.5f}" for x,y in points)
        curve=f'<polyline id="{key}-curve" points="{vertices}" fill="none" stroke="#28668c" stroke-width="1.5"/>'
        key+="-legend"
        offset=transform(legend_offset(name,corner))
        entry=(f'<g id="{key}" transform="{offset}">'
               '<path d="M0 0H16" fill="none" stroke="#28668c" stroke-width="1.5"/>'
               '<circle cx="8" cy="0" r="2.5" fill="#28668c"/>'
               f'<text id="{key}-label" x="20" y="4" font-size="10" font-family="monospace">{escape(label)}</text></g>')
        return curve,entry

    def title(self, name, direction, x, y, label):
        size = self.sizes[name, direction]
        return f'<text id="{name}-{direction}" x="{x}" y="{y}" font-size="{size}" text-anchor="middle" font-family="sans-serif">{escape(label)}</text>'

    def draw_panel(self, name, left):
        values = self.values
        coordinates = values["series"][self.panels[name]]
        xs, ys = zip(*((Decimal(str(x)),Decimal(str(y))) for x,y in coordinates))
        caption = values["labels"][self.panels[name]]
        items = [f'<g id="panel-{name}"><text x="{left+10}" y="20" font-size="16">{name}</text>',
                 f'<path d="M{left+42} 57V201H{left+278}" fill="none" stroke="#506478"/>',
                 self.title(name, "x", left+160, 240, values["labels"]["x"]),
                 self.title(name, "y", left+160, 38, caption)]
        points=list(zip(project(xs,left+56,left+262),project(ys,186,66)))
        curve,entry=self.series_art(name,points) if name in self.legends else ("","")
        items.append(curve)
        for index, (cx, cy) in enumerate(points):
            x, y = coordinates[index]
            items.append(f'<circle id="{name}-p{index+1}" cx="{cx:.5f}" cy="{cy:.5f}" r="4" fill="#28668c"><title>{x}, {y}</title></circle>')
        return "".join(items)+entry+"</g>"

    def render(self):
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 260" width="640" height="260">'
                + self.draw_panel("A",0) + self.draw_panel("B",320) + "</svg>")


def main():
    job = json.load(sys.stdin)
    drawing = Drawing(job["data"])
    exec(compile(job["source"], "figure.py", "exec"), {"__builtins__": {}, "panel": drawing.panel, "axis": drawing.axis, "legend": drawing.legend})
    print(json.dumps({"svg": drawing.render(), "python": sys.version.split()[0]}))


if __name__ == "__main__":
    main()
