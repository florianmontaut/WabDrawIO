"""Routage orthogonal des fils avec zones d'exclusion autour des connecteurs.

draw.io route les fils orthogonaux sans tenir compte des autres formes : un fil
passe volontiers sous un connecteur, et tout se chevauche dès qu'on en déplace
un. Ici chaque fil est routé autour des connecteurs, bornes et renvois,
agrandis d'une marge d'exclusion (`route_clearance`) :

1. départ de la broche vers l'extérieur de son connecteur (côté du numéro de
   broche), jusqu'au bord de la zone d'exclusion ;
2. plus court chemin orthogonal (A*) sur une grille creuse formée des bords
   des zones d'exclusion et des couloirs entre elles, avec une pénalité par
   coude et une pénalité pour réutiliser un tronçon déjà pris par un fil ;
3. le résultat est écrit en points de passage standard draw.io (et sens de
   sortie / d'arrivée) : le tracé est le même dans draw.io desktop et en PDF.
"""
from __future__ import annotations

import bisect
import heapq
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

from .folio import FOLIO_LAYER, Rect, folio_geometry_of
from .reader import CellInfo, abs_rect, index_cells
from .wires import is_end_label, is_wiring_page, set_style_keys

BEND = 40.0        # pénalité par coude (px)
SHARED = 6.0       # surcoût relatif d'un tronçon déjà emprunté par un autre fil
TRACK = 8.0        # écart entre fils parallèles dans un même couloir (px)
TRACKS = 6         # pistes parallèles ajoutées de part et d'autre de chaque zone d'exclusion
HARD = 3.0         # marge infranchissable autour d'un connecteur (px)
SOFT = 5.0         # surcoût d'un tronçon dans une zone d'exclusion : évitée, mais franchissable
                   # quand les connecteurs sont trop serrés (petite taille d'affichage)
DIRS = {"L": (-1, 0), "R": (1, 0), "U": (0, -1), "D": (0, 1)}


@dataclass
class End:
    point: tuple[float, float]      # point d'accroche (bord de la broche)
    side: str                       # L / R / U / D : sens de sortie
    own: Optional[int]              # obstacle auquel appartient l'extrémité
    constraint: tuple[float, float]  # exitX/exitY draw.io


@dataclass
class RouteResult:
    routes: dict[str, dict] = field(default_factory=dict)   # id d'arête -> {points, style}
    failed: list[str] = field(default_factory=list)


def _inflate(r: Rect, c: float) -> Rect:
    return Rect(r.x - c, r.y - c, r.w + 2 * c, r.h + 2 * c)


def _ancestor(cells: dict[str, CellInfo], cid: str, kinds: tuple[str, ...]) -> Optional[str]:
    cur = cells.get(cid)
    while cur is not None:
        if cur.data.get("wab_type") in kinds:
            return cur.id
        cur = cells.get(cur.parent or "")
    return None


class PageRouter:
    def __init__(self, model: ET.Element, clearance: float = 12.0):
        self.model = model
        self.c = clearance
        self.cells = index_cells(model)
        self.obstacles: list[Rect] = []   # obstacles durs (forme + HARD)
        self.soft: list[Rect] = []        # zones d'exclusion (forme + marge réglable)
        self.owner: dict[str, int] = {}
        for c in self.cells.values():
            kind = c.data.get("wab_type")
            if kind in ("connector", "terminal_group", "offpage"):
                x, y, w, h = self._shape_rect(c.id)
                self.owner[c.id] = len(self.obstacles)
                self.obstacles.append(_inflate(Rect(x, y, w, h), HARD))
                self.soft.append(_inflate(Rect(x, y, w, h), max(clearance, HARD)))
        # zone de routage : intérieur du cadre du folio ; cartouche et légende sont des obstacles
        if any(e.get("id") == FOLIO_LAYER for e in model.find("root")):
            g = folio_geometry_of(model)
            self.bounds = g.inner
            for r in (g.title_block, g.legend):
                self.obstacles.append(_inflate(r, HARD))
                self.soft.append(_inflate(r, max(clearance, HARD)))
        else:
            self.bounds = Rect(0, 0, float(model.get("pageWidth", 1654)), float(model.get("pageHeight", 1169)))
        self.used: set[tuple] = set()

    def _shape_rect(self, cid: str) -> tuple[float, float, float, float]:
        """Emprise d'une forme et de ses enfants (le libellé sous un connecteur compris)."""
        x, y, w, h = abs_rect(self.cells, cid)
        x1, y1 = x + w, y + h
        for c in self.cells.values():
            if c.parent == cid and not c.edge:
                cx, cy, cw, ch = abs_rect(self.cells, c.id)
                x, y, x1, y1 = min(x, cx), min(y, cy), max(x1, cx + cw), max(y1, cy + ch)
        return x, y, x1 - x, y1 - y

    # ------------------------------------------------------------ extrémités
    def end(self, cid: str, toward: tuple[float, float]) -> Optional[End]:
        c = self.cells.get(cid)
        if c is None:
            return None
        if cid.startswith("wab:pinname:"):
            c = self.cells.get(cid.replace("wab:pinname:", "wab:pin:", 1)) or c
        x, y, w, h = abs_rect(self.cells, c.id)
        kind = c.data.get("wab_type")
        if kind == "pin":
            side = "R" if "[[1,0.5]]" in c.style else "L"
            own = self.owner.get(_ancestor(self.cells, c.id, ("connector",)) or "")
            px = x + w if side == "R" else x
            return End((px, y + h / 2), side, own, (1.0 if side == "R" else 0.0, 0.5))
        if kind in ("terminal", "offpage"):
            cx, cy = x + w / 2, y + h / 2
            side = "R" if toward[0] >= cx else "L"
            group = _ancestor(self.cells, c.id, ("terminal_group", "offpage"))
            own = self.owner.get(group or "")
            px = x + w if side == "R" else x
            return End((px, cy), side, own, (1.0 if side == "R" else 0.0, 0.5))
        return None

    def _stub(self, e: End) -> tuple[float, float]:
        x, y = e.point
        if e.own is None:
            return x + DIRS[e.side][0] * self.c, y + DIRS[e.side][1] * self.c
        o = self.obstacles[e.own]
        return {"L": (o.x, y), "R": (o.right, y), "U": (x, o.y), "D": (x, o.bottom)}[e.side]

    # ------------------------------------------------------------ grille creuse
    def _grid(self, extra_pts: list[tuple[float, float]]):
        xs, ys = set(), set()
        bx0, by0, w, h = self.bounds.x + 2, self.bounds.y + 2, self.bounds.right - 2, self.bounds.bottom - 2
        xs.update((bx0, w))
        ys.update((by0, h))
        inner = max(1, int(self.c // TRACK))
        for o in self.obstacles:          # pistes dans la zone d'exclusion (franchissable si besoin)
            for k in range(inner + 1):
                xs.update((o.x - k * TRACK, o.right + k * TRACK))
                ys.update((o.y - k * TRACK, o.bottom + k * TRACK))
        for o in self.soft:
            # bord de la zone d'exclusion + pistes parallèles vers l'extérieur
            for k in range(TRACKS + 1):
                xs.update((o.x - k * TRACK, o.right + k * TRACK))
                ys.update((o.y - k * TRACK, o.bottom + k * TRACK))
        for px, py in extra_pts:
            for k in range(TRACKS + 1):  # chaque fil peut s'écarter de son voisin dès la sortie
                xs.update((px - k * TRACK, px + k * TRACK))
            xs.add(px)
            ys.add(py)
        xs = {x for x in xs if bx0 <= x <= w}
        ys = {y for y in ys if by0 <= y <= h}
        xs, ys = sorted(xs), sorted(ys)
        # couloirs : milieux entre lignes voisines (fils mieux espacés des formes)
        xs = sorted(set(xs) | {(a + b) / 2 for a, b in zip(xs, xs[1:]) if b - a > 4 * self.c})
        ys = sorted(set(ys) | {(a + b) / 2 for a, b in zip(ys, ys[1:]) if b - a > 4 * self.c})
        return xs, ys

    def _blocked(self, xs, ys):
        nx, ny = len(xs), len(ys)
        node = bytearray(nx * ny)
        hseg = bytearray(nx * ny)     # segment (i,j)-(i+1,j)
        vseg = bytearray(nx * ny)     # segment (i,j)-(i,j+1)
        for o in self.obstacles:
            i0, i1 = bisect.bisect_left(xs, o.x), bisect.bisect_right(xs, o.right) - 1
            j0, j1 = bisect.bisect_left(ys, o.y), bisect.bisect_right(ys, o.bottom) - 1
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    inside_x = o.x < xs[i] < o.right
                    inside_y = o.y < ys[j] < o.bottom
                    if inside_x and inside_y:
                        node[i * ny + j] = 1
                    if inside_y and i < i1:
                        hseg[i * ny + j] = 1
                    if inside_x and j < j1:
                        vseg[i * ny + j] = 1
        # tronçons dans une zone d'exclusion : franchissables, mais coûteux
        hsoft = bytearray(nx * ny)
        vsoft = bytearray(nx * ny)
        for o in self.soft:
            i0, i1 = bisect.bisect_left(xs, o.x), bisect.bisect_right(xs, o.right) - 1
            j0, j1 = bisect.bisect_left(ys, o.y), bisect.bisect_right(ys, o.bottom) - 1
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    if o.y < ys[j] < o.bottom and i < i1:
                        hsoft[i * ny + j] = 1
                    if o.x < xs[i] < o.right and j < j1:
                        vsoft[i * ny + j] = 1
        return node, hseg, vseg, hsoft, vsoft

    # ------------------------------------------------------------ A*
    def _astar(self, xs, ys, blocked, a, b, start_dir, end_dir):
        node, hseg, vseg, hsoft, vsoft = blocked
        ny = len(ys)
        si, sj = xs.index(a[0]), ys.index(a[1])
        ti, tj = xs.index(b[0]), ys.index(b[1])
        goal_dir = {"L": "R", "R": "L", "U": "D", "D": "U"}[end_dir]  # sens d'arrivée sur le talon
        hx, hy = xs[ti], ys[tj]
        start = (si, sj, start_dir)
        dist = {start: 0.0}
        prev = {}
        heap = [(abs(xs[si] - hx) + abs(ys[sj] - hy), 0.0, start)]
        while heap:
            f, g, s = heapq.heappop(heap)
            if g > dist.get(s, 1e18):
                continue
            i, j, d = s
            if (i, j) == (ti, tj):
                path = [(i, j)]
                while s in prev:
                    s = prev[s]
                    path.append((s[0], s[1]))
                return [(xs[p], ys[q]) for p, q in reversed(path)], g + (0 if d == goal_dir else BEND)
            for nd, (dx, dy) in DIRS.items():
                ni, nj = i + dx, j + dy
                if not (0 <= ni < len(xs) and 0 <= nj < ny):
                    continue
                if node[ni * ny + nj] and (ni, nj) != (ti, tj):
                    continue
                if dx and hseg[min(i, ni) * ny + j]:
                    continue
                if dy and vseg[i * ny + min(j, nj)]:
                    continue
                seg = (min(i, ni), min(j, nj), dx != 0)
                length = abs(xs[ni] - xs[i]) + abs(ys[nj] - ys[j])
                soft = hsoft[min(i, ni) * ny + j] if dx else vsoft[i * ny + min(j, nj)]
                cost = (length * (1 + SHARED if seg in self.used else 1) * (SOFT if soft else 1)
                        + (BEND if nd != d else 0))
                ns = (ni, nj, nd)
                ng = g + cost
                if ng < dist.get(ns, 1e18):
                    dist[ns] = ng
                    prev[ns] = s
                    heapq.heappush(heap, (ng + abs(xs[ni] - hx) + abs(ys[nj] - hy), ng, ns))
        return None, None

    def route(self, edge: CellInfo) -> Optional[dict]:
        src, tgt = self.cells.get(edge.source or ""), self.cells.get(edge.target or "")
        if src is None or tgt is None:
            return None
        sx, sy, sw, sh = abs_rect(self.cells, src.id)
        tx, ty, tw, th = abs_rect(self.cells, tgt.id)
        ea = self.end(src.id, (tx + tw / 2, ty + th / 2))
        eb = self.end(tgt.id, (sx + sw / 2, sy + sh / 2))
        if ea is None or eb is None:
            return None
        a, b = self._stub(ea), self._stub(eb)
        xs, ys = self._grid([a, b])
        blocked = self._blocked(xs, ys)
        path, _ = self._astar(xs, ys, blocked, a, b, ea.side, eb.side)
        if path is None:
            return None
        ny = len(ys)
        for (x0, y0), (x1, y1) in zip(path, path[1:]):
            i0, i1 = xs.index(x0), xs.index(x1)
            j0, j1 = ys.index(y0), ys.index(y1)
            self.used.add((min(i0, i1), min(j0, j1), i0 != i1))
        pts = _simplify([ea.point] + path + [eb.point])[1:-1]
        # points relatifs au parent de l'arête (draw.io : coordonnées du conteneur)
        ox = oy = 0.0
        if edge.parent and edge.parent in self.cells and self.cells[edge.parent].parent != "0":
            ox, oy, _, _ = abs_rect(self.cells, edge.parent)
        return {"points": [[round(x - ox, 1), round(y - oy, 1)] for x, y in pts],
                "style": {"edgeStyle": "orthogonalEdgeStyle", "rounded": "0",
                          "exitX": ea.constraint[0], "exitY": ea.constraint[1], "exitDx": 0, "exitDy": 0,
                          "exitPerimeter": 0,
                          "entryX": eb.constraint[0], "entryY": eb.constraint[1], "entryDx": 0, "entryDy": 0,
                          "entryPerimeter": 0}}


def _simplify(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in pts:
        if out and abs(out[-1][0] - p[0]) < 1e-6 and abs(out[-1][1] - p[1]) < 1e-6:
            continue
        out.append(p)
        while len(out) >= 3:
            (x0, y0), (x1, y1), (x2, y2) = out[-3:]
            if (abs(x0 - x1) < 1e-6 and abs(x1 - x2) < 1e-6) or (abs(y0 - y1) < 1e-6 and abs(y1 - y2) < 1e-6):
                out.pop(-2)
            else:
                break
    return out


def _wire_edges(cells: dict[str, CellInfo]) -> list[CellInfo]:
    def is_end(cid):
        c = cells.get(cid or "")
        return c is not None and (c.data.get("wab_type") in ("pin", "terminal", "offpage") or
                                  (c.id.startswith("wab:pinname:")))
    return [c for c in cells.values()
            if c.edge and not is_end_label(c.id) and is_end(c.source) and is_end(c.target)]


def route_page(model: ET.Element, clearance: float = 12.0, only: Optional[set[str]] = None,
               moved: Optional[set[str]] = None) -> RouteResult:
    """Calcule les trajets des fils d'un folio.
    only : identifiants d'arêtes à router ; moved : sommets déplacés -> fils qui y sont rattachés."""
    router = PageRouter(model, clearance)
    edges = _wire_edges(router.cells)
    if moved:
        hit = set()
        for e in edges:
            for end in (e.source, e.target):
                cur = router.cells.get(end or "")
                while cur is not None:
                    if cur.id in moved:
                        hit.add(e.id)
                        break
                    cur = router.cells.get(cur.parent or "")
        only = (only or set()) | hit
    if only is not None:
        edges = [e for e in edges if e.id in only]
    # les plus courts d'abord : ils prennent les couloirs directs
    def span(e):
        a, b = router.cells[e.source], router.cells[e.target]
        ax, ay, _, _ = abs_rect(router.cells, a.id)
        bx, by, _, _ = abs_rect(router.cells, b.id)
        return abs(ax - bx) + abs(ay - by)
    result = RouteResult()
    for e in sorted(edges, key=span):
        r = router.route(e)
        if r is None:
            result.failed.append(e.id)
        else:
            result.routes[e.id] = r
    return result


def apply_routes(model: ET.Element, routes: dict[str, dict]) -> int:
    cells = index_cells(model)
    n = 0
    for eid, r in routes.items():
        c = cells.get(eid)
        if c is None or not c.edge:
            continue
        cell = c.elem if c.elem.tag == "mxCell" else c.elem.find("mxCell")
        cell.set("style", set_style_keys(cell.get("style", ""), **{k: v for k, v in r["style"].items()}))
        geo = cell.find("mxGeometry")
        if geo is None:
            geo = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        for arr in geo.findall("Array"):
            if arr.get("as") == "points":
                geo.remove(arr)
        arr = ET.SubElement(geo, "Array", {"as": "points"})
        for x, y in r["points"]:
            ET.SubElement(arr, "mxPoint", {"x": f"{x:g}", "y": f"{y:g}"})
        n += 1
    return n


def route_pages(pages: list, clearance: float = 12.0, page_names: Optional[set[str]] = None) -> dict[str, RouteResult]:
    """Route tous les fils des folios de câblage (ou de ceux nommés) et écrit les trajets."""
    out = {}
    for name, model in pages:
        if not is_wiring_page(name) or (page_names and name not in page_names):
            continue
        res = route_page(model, clearance)
        apply_routes(model, res.routes)
        out[name] = res
    return out
