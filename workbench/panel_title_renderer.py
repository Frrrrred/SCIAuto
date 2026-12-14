"""Extension for an archived Drawing renderer; the base retains its numeric projection."""

def title_drawing(base):
    class AxisTitleDrawing(base):
        def __init__(self, values):
            super().__init__(values)
            self.appearance = {}

        def axis(self, panel, direction, size, *, label=None, style="normal"):
            super().axis(panel,direction,size)
            self.appearance[panel,direction] = label,style

        def title(self, name, direction, x, y, label):
            replacement,style = self.appearance[name,direction]
            title = super().title(name,direction,x,y,label if replacement is None else replacement)
            if style=="italic":
                return title.replace(' text-anchor=', ' font-style="italic" text-anchor=', 1)
            return title
    return AxisTitleDrawing
