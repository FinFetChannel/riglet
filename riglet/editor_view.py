"""Shared pan/zoom viewport math for the pygame editors."""


class View:
    def __init__(self, zoom=1.0, pan=None):
        self.zoom = zoom
        self.pan = list(pan or [0.0, 0.0])

    def w2s(self, p):
        return (p[0] * self.zoom + self.pan[0],
                p[1] * self.zoom + self.pan[1])

    def s2w(self, p):
        return ((p[0] - self.pan[0]) / self.zoom,
                (p[1] - self.pan[1]) / self.zoom)

    def zoom_at(self, pos, factor, min_zoom=0.5, max_zoom=3.0):
        z = min(max_zoom, max(min_zoom, self.zoom * factor))
        if z == self.zoom:
            return
        wx, wy = self.s2w(pos)
        self.zoom = z
        self.pan[0] = pos[0] - wx * z
        self.pan[1] = pos[1] - wy * z

    def reset(self):
        self.zoom = 1.0
        self.pan[0] = 0.0
        self.pan[1] = 0.0


__all__ = ["View"]
