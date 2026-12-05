"""Vue détaillée d'un connecteur : table de brochage draw.io.

Deux rendus visuellement proches, pour trancher la décision D1 :

* ``table`` : vraie table draw.io (shape=table / tableRow / partialRectangle),
  éditable comme un tableau ; la cellule « numéro » de chaque broche est
  connectable, avec un identifiant et des données propres.
* ``ports``  : conteneur + rectangles libres, une cellule connectable par
  broche ; plus robuste pour l'accroche des fils, moins « tableau ».

Dans les deux cas, chaque numéro de broche est une cellule
``wab:pin:<instance>:<connecteur>:<broche>`` portant l'attribut ``wab_pin``.
Un fil tracé à la main s'y accroche et reste accroché à la régénération.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from ..model import BoardConnector, ConnectorType, LayoutStyle, Pin, PinKind, natural_key
from .core import Cell, Geometry, make_id, style

Render = Literal["table", "ports"]

ROW_H = 20
HEADER_H = 26
NUM_W = 34
CAPTION_H = 30
FONT = 11


@dataclass(frozen=True)
class Slot:
    """Une case de la table : numéro ou nom d'une broche, ou case vide."""
    role: Literal["num", "name", "blank"]
    pin: Optional[Pin] = None
    side: Literal["left", "right"] = "left"   # côté où s'accroche le fil


# --------------------------------------------------------------------------
# Calcul des lignes (pur, testable)
# --------------------------------------------------------------------------
def _pair(left: Optional[Pin], right: Optional[Pin], mirror: bool) -> list[Slot]:
    row = [
        Slot("num", left, "left") if left else Slot("blank"),
        Slot("name", left, "left") if left else Slot("blank"),
        Slot("name", right, "right") if right else Slot("blank"),
        Slot("num", right, "right") if right else Slot("blank"),
    ]
    if mirror:
        row = [Slot(s.role, s.pin, "right" if s.side == "left" else "left") for s in reversed(row)]
    return row


def layout_rows(conn: BoardConnector) -> list[list[Slot]]:
    pins = conn.sorted_pins()
    lay = conn.layout
    if lay.style == LayoutStyle.SINGLE:
        if lay.pin_side == "left":
            return [[Slot("num", p, "left"), Slot("name", p, "left")] for p in pins]
        return [[Slot("name", p, "right"), Slot("num", p, "right")] for p in pins]

    if lay.style == LayoutStyle.DUAL_ODD_EVEN:
        rows: dict[int, list[Optional[Pin]]] = {}
        for p in pins:
            try:
                k = int(p.n)
            except ValueError as exc:
                raise ValueError(f"{conn.ref} : broche '{p.n}' non numérique en pair/impair") from exc
            rows.setdefault((k + 1) // 2, [None, None])[(k + 1) % 2] = p
        return [_pair(rows[i][0], rows[i][1], lay.mirror) for i in sorted(rows)]

    if lay.style == LayoutStyle.DUAL_INCREMENTAL:
        half = (len(pins) + 1) // 2
        left, right = pins[:half], pins[half:]
        right += [None] * (half - len(right))
        return [_pair(l, r, lay.mirror) for l, r in zip(left, right)]

    if lay.style == LayoutStyle.AB_ROWS:
        cols: dict[str, dict[int, Pin]] = {}
        for p in pins:
            letter, num = p.n[0].upper(), p.n[1:]
            if not num.isdigit():
                raise ValueError(f"{conn.ref} : broche '{p.n}' hors format A/B")
            cols.setdefault(letter, {})[int(num)] = p
        letters = sorted(cols)
        if len(letters) > 2:
            raise ValueError(f"{conn.ref} : plus de deux rangées ({letters})")
        a = cols.get(letters[0], {}) if letters else {}
        b = cols.get(letters[1], {}) if len(letters) > 1 else {}
        idx = sorted(set(a) | set(b))
        return [_pair(a.get(i), b.get(i), lay.mirror) for i in idx]

    raise ValueError(f"style inconnu {lay.style}")


def column_widths(rows: list[list[Slot]]) -> list[int]:
    if not rows:
        return [NUM_W, 80]
    widths = []
    for j in range(len(rows[0])):
        if any(r[j].role == "num" for r in rows):
            widths.append(NUM_W)
        else:
            longest = max((len(r[j].pin.name) for r in rows if r[j].pin), default=4)
            # ~7.6 px par caractère en 11 pt (majuscules), + marges
            widths.append(max(70, int(longest * 7.6) + 18))
    return widths


# --------------------------------------------------------------------------
# Émission des cellules
# --------------------------------------------------------------------------
def _font_color(pin: Optional[Pin]) -> Optional[str]:
    if pin is None:
        return None
    if pin.kind in (PinKind.NC, PinKind.REMOVED):
        return "#999999"
    return None


def _pin_data(instance: str, conn: BoardConnector, pin: Pin) -> dict[str, str]:
    data = {
        "wab_type": "pin",
        "wab_pin": f"{instance}-{conn.ref}/{pin.n}",
        "signal_board": pin.name,
        "kind": pin.kind.value,
    }
    if pin.dir:
        data["dir"] = pin.dir.value
    return data


@dataclass
class ConnectorDrawing:
    cells: list[Cell]
    width: float
    height: float
    root_id: str


def draw_connector(instance: str, conn: BoardConnector, ctype: ConnectorType,
                   x: float = 0, y: float = 0, parent: str = "1",
                   render: Render = "table") -> ConnectorDrawing:
    rows = layout_rows(conn)
    widths = column_widths(rows)
    table_w = sum(widths)
    table_h = HEADER_H + ROW_H * len(rows)
    total_h = table_h + CAPTION_H
    ref = f"{instance}-{conn.ref}"

    group_id = make_id("conn", instance, conn.ref)
    cells: list[Cell] = [Cell(
        id=group_id, parent=parent, value="",
        style=style("group", container=1, collapsible=0, recursiveResize=0),
        geometry=Geometry(x, y, table_w, total_h),
        data={"wab_type": "connector", "wab_conn": ref, "connector_type": ctype.id,
              "family": ctype.family, "n_points": str(ctype.n_points),
              "article_code": ctype.article_code or "", "manufacturer": ctype.manufacturer or "",
              "function": conn.function or ""},
    )]

    head_id = make_id("table", instance, conn.ref)
    if render == "table":
        cells.append(Cell(
            id=head_id, parent=group_id, value=ref,
            style=style("shape=table", startSize=HEADER_H, container=1, collapsible=0,
                        childLayout="tableLayout", fontStyle=1, fontSize=12,
                        fillColor="#DAE8FC", strokeColor="#000000", html=1),
            geometry=Geometry(0, 0, table_w, table_h)))
    else:
        cells.append(Cell(
            id=head_id, parent=group_id, value=ref,
            style=style("swimlane", startSize=HEADER_H, container=1, collapsible=0,
                        fontStyle=1, fontSize=12, fillColor="#DAE8FC", swimlaneFillColor="#FFFFFF",
                        strokeColor="#000000", html=1, childLayout=None),
            geometry=Geometry(0, 0, table_w, table_h)))

    for i, row in enumerate(rows):
        row_y = HEADER_H + i * ROW_H
        row_parent = head_id
        if render == "table":
            row_id = make_id("row", instance, conn.ref, str(i))
            cells.append(Cell(
                id=row_id, parent=head_id,
                style=style("shape=tableRow", horizontal=0, startSize=0, swimlaneHead=0,
                            swimlaneBody=0, strokeColor="inherit", top=0, left=0, bottom=0,
                            right=0, collapsible=0, dropTarget=0, fillColor="none",
                            points="[[0,0.5],[1,0.5]]", portConstraint="eastwest"),
                geometry=Geometry(0, row_y, table_w, ROW_H)))
            row_parent = row_id

        cx = 0
        for j, slot in enumerate(row):
            w = widths[j]
            gx, gy = (cx, 0) if render == "table" else (cx, row_y)
            common = dict(html=1, whiteSpace="wrap", overflow="hidden", fontSize=FONT,
                          fontColor=_font_color(slot.pin), strokeColor="inherit")
            if render == "table":
                base = style("shape=partialRectangle", fillColor="none", top=0, left=0,
                             bottom=0, right=0, pointerEvents=1, **common)
            else:
                base = style("rounded=0", fillColor="#FFFFFF", **common)

            if slot.role == "num":
                pin = slot.pin
                port = "[[0,0.5]]" if slot.side == "left" else "[[1,0.5]]"
                cells.append(Cell(
                    id=make_id("pin", instance, conn.ref, pin.n), parent=row_parent, value=pin.n,
                    style=style(base, connectable=1, align="center", fontStyle=1,
                                points=port, portConstraint="eastwest" if render == "table" else None),
                    geometry=Geometry(gx, gy, w, ROW_H),
                    data=_pin_data(instance, conn, pin)))
            elif slot.role == "name":
                pin = slot.pin
                align = "left" if slot.side == "left" else "right"
                cells.append(Cell(
                    id=make_id("pinname", instance, conn.ref, pin.n), parent=row_parent,
                    value=pin.name,
                    style=style(base, connectable=0, align=align, spacingLeft=4, spacingRight=4),
                    geometry=Geometry(gx, gy, w, ROW_H)))
            else:
                cells.append(Cell(
                    id=make_id("blank", instance, conn.ref, f"{i}_{j}"), parent=row_parent,
                    style=style(base, connectable=0), geometry=Geometry(gx, gy, w, ROW_H)))
            cx += w

    caption = ctype.label
    if conn.function:
        caption += f"<br><i>{conn.function}</i>"
    cells.append(Cell(
        id=make_id("caption", instance, conn.ref), parent=group_id, value=caption,
        style=style("text", html=1, align="center", verticalAlign="top", fontSize=10,
                    whiteSpace="wrap", connectable=0),
        geometry=Geometry(0, table_h + 2, table_w, CAPTION_H - 2)))

    return ConnectorDrawing(cells, table_w, total_h, group_id)
