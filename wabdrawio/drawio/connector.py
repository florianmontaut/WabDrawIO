"""Vue détaillée d'un connecteur : table de brochage draw.io.

Deux rendus visuellement proches :

* ``ports`` (par défaut, décision D1 du 5 décembre 2026) : conteneur +
  rectangles, une cellule connectable par broche ; seul le numéro de broche
  accepte un fil (cadre, en-tête et noms ne sont pas connectables).
* ``table`` : vraie table draw.io (shape=table / tableRow / partialRectangle),
  conservée en option.

Dans les deux cas, chaque numéro de broche est une cellule
``wab:pin:<instance>:<connecteur>:<broche>`` portant l'attribut ``wab_pin``.
Un fil tracé à la main s'y accroche et reste accroché à la régénération.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from ..model import BORNIER_FAMILY, BoardConnector, ConnectorType, LayoutStyle, Pin, PinKind, natural_key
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


def layout_rows(conn: BoardConnector, bornier: bool = False) -> list[list[Slot]]:
    pins = conn.sorted_pins()
    lay = conn.layout
    if bornier:   # borne : côté armoire à gauche, nom au centre, côté terrain à droite
        return [[Slot("num", p, "left"), Slot("name", p, "left"), Slot("num", p, "right")] for p in pins]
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


HEADER_FILL = {"electric": "#DAE8FC", "pneumatic": "#D5E8D4", "hydraulic": "#F8CECC", "bornier": "#E6E6E6"}


def pin_label(pin: Pin, ctype: Optional[ConnectorType] = None) -> str:
    """Texte affiché à côté du numéro : nom de la broche ; pour un orifice de raccord fluide,
    nom puis filetage et Ø du tube (« P · G1/4 · Ø8 »)."""
    if ctype is None or not ctype.fluid:
        return pin.name
    thread = pin.thread or ctype.thread
    diameter = pin.diameter or ctype.diameter
    parts = [pin.name, thread, f"Ø{diameter:g}" if diameter else None]
    return " · ".join(x for x in parts if x)


def column_widths(rows: list[list[Slot]], k: float = 1.0, label=None) -> list[float]:
    """Largeurs de colonnes ; k = taille d'affichage des connecteurs (1 = 100 %)."""
    if not rows:
        return [round(NUM_W * k), round(80 * k)]
    widths = []
    for j in range(len(rows[0])):
        if any(r[j].role == "num" for r in rows):
            widths.append(round(NUM_W * k))
        else:
            label = label or (lambda p: p.name)
            longest = max((len(label(r[j].pin)) for r in rows if r[j].pin), default=4)
            # ~7.6 px par caractère en 11 px (majuscules), + marges
            widths.append(round(max(70, longest * 7.6 + 18) * k))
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


def conn_ref(instance: str, ref: str) -> str:
    """Repère complet : « LV-P3 » ; un connecteur externe n'a pas d'instance : « J3 »."""
    return f"{instance}-{ref}" if instance else ref


def _pin_data(instance: str, conn: BoardConnector, pin: Pin) -> dict[str, str]:
    data = {
        "wab_type": "pin",
        "wab_pin": f"{conn_ref(instance, conn.ref)}/{pin.n}",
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
                   render: Render = "ports", k: float = 1.0, alias: str = "",
                   external: bool = False) -> ConnectorDrawing:
    """k : taille d'affichage (hauteur de ligne, colonnes, polices), réglable par l'utilisateur
    pour libérer de la place à la symbolique de l'équipement autour des connecteurs."""
    bornier = ctype.family == BORNIER_FAMILY
    rows = layout_rows(conn, bornier)
    label = lambda p: pin_label(p, ctype)
    widths = column_widths(rows, k, label)
    row_h, head_h, cap_h = round(ROW_H * k, 1), round(HEADER_H * k, 1), round(CAPTION_H * k, 1)
    font = round(FONT * k, 1)
    table_w = sum(widths)
    table_h = head_h + row_h * len(rows)
    total_h = table_h + cap_h
    ref = conn_ref(instance, conn.ref)
    header = ref + (f' / <font color="#FF0000">{alias}</font>' if alias else "")
    if external and conn.location:
        header = f"{conn.location} {header}"
    fill = HEADER_FILL["bornier" if bornier else ctype.domain]

    group_id = make_id("conn", instance, conn.ref)
    data = {"wab_type": "connector", "wab_conn": ref, "connector_type": ctype.id,
            "family": ctype.family, "n_points": str(ctype.n_points),
            "article_code": ctype.article_code or "", "manufacturer": ctype.manufacturer or "",
            "function": conn.function or "", "alias": alias, "connector_scale": f"{k:g}",
            "domain": ctype.domain, **({"wab_location": conn.location} if external and conn.location else {}),
            **({"wab_external": "1"} if external else {})}
    head_id = make_id("table", instance, conn.ref)
    if render == "ports":
        # Un seul bloc déplaçable : l'en-tête porte le connecteur ; broches, noms et libellé
        # sont ses enfants, fixes. Le libellé dépasse sous le bloc (non découpé par draw.io).
        cells: list[Cell] = [Cell(
            id=group_id, parent=parent, value=header,
            style=style("swimlane", startSize=head_h, container=1, collapsible=0, fontStyle=1,
                        fontSize=round(12 * k, 1), fillColor=fill, swimlaneFillColor="#FFFFFF",
                        strokeColor="#000000", html=1, connectable=0, resizable=0, dropTarget=0),
            geometry=Geometry(x, y, table_w, table_h), data=data)]
        head_id = group_id
    else:
        cells = [Cell(
            id=group_id, parent=parent, value="",
            style=style("group", container=1, collapsible=0, recursiveResize=0, connectable=0),
            geometry=Geometry(x, y, table_w, total_h), data=data)]
    if render == "table":
        cells.append(Cell(
            id=head_id, parent=group_id, value=header,
            style=style("shape=table", startSize=head_h, container=1, collapsible=0,
                        childLayout="tableLayout", fontStyle=1, fontSize=round(12 * k, 1),
                        fillColor=fill, strokeColor="#000000", html=1),
            geometry=Geometry(0, 0, table_w, table_h)))

    for i, row in enumerate(rows):
        row_y = head_h + i * row_h
        row_parent = head_id
        if render == "table":
            row_id = make_id("row", instance, conn.ref, str(i))
            cells.append(Cell(
                id=row_id, parent=head_id,
                style=style("shape=tableRow", horizontal=0, startSize=0, swimlaneHead=0,
                            swimlaneBody=0, strokeColor="inherit", top=0, left=0, bottom=0,
                            right=0, collapsible=0, dropTarget=0, fillColor="none",
                            points="[[0,0.5],[1,0.5]]", portConstraint="eastwest"),
                geometry=Geometry(0, row_y, table_w, row_h)))
            row_parent = row_id

        cx = 0
        for j, slot in enumerate(row):
            w = widths[j]
            gx, gy = (cx, 0) if render == "table" else (cx, row_y)
            common = dict(html=1, whiteSpace="wrap", overflow="hidden", fontSize=font,
                          movable=0, resizable=0, deletable=0, editable=0,
                          fontColor=_font_color(slot.pin), strokeColor="inherit")
            if render == "table":
                base = style("shape=partialRectangle", fillColor="none", top=0, left=0,
                             bottom=0, right=0, pointerEvents=1, **common)
            else:
                base = style("rounded=0", fillColor="#FFFFFF", **common)

            if slot.role == "num":
                pin = slot.pin
                port = "[[0,0.5]]" if slot.side == "left" else "[[1,0.5]]"
                # bornier : la même borne s'accroche des deux côtés (cellule de droite « wab:pinR: »)
                kind = "pinR" if bornier and slot.side == "right" else "pin"
                cells.append(Cell(
                    id=make_id(kind, instance, conn.ref, pin.n), parent=row_parent, value=pin.n,
                    style=style(base, connectable=1, align="center", fontStyle=1,
                                points=port, portConstraint="eastwest" if render == "table" else None),
                    geometry=Geometry(gx, gy, w, row_h),
                    data=_pin_data(instance, conn, pin)))
            elif slot.role == "name":
                pin = slot.pin
                align = "center" if bornier else ("left" if slot.side == "left" else "right")
                cells.append(Cell(
                    id=make_id("pinname", instance, conn.ref, pin.n), parent=row_parent,
                    value=label(pin),
                    style=style(base, connectable=0, align=align, spacingLeft=round(4 * k, 1), spacingRight=round(4 * k, 1)),
                    geometry=Geometry(gx, gy, w, row_h)))
            else:
                cells.append(Cell(
                    id=make_id("blank", instance, conn.ref, f"{i}_{j}"), parent=row_parent,
                    style=style(base, connectable=0), geometry=Geometry(gx, gy, w, row_h)))
            cx += w

    # pontets : barre verticale à droite des bornes reliées
    if render == "ports":
        row_of = {s.pin.n: i for i, r in enumerate(rows) for s in r if s.pin is not None}
        try:
            groups = conn.bridge_groups()
        except ValueError:
            groups = []
        for g, members in enumerate(groups):
            idx = sorted(row_of[n] for n in members if n in row_of)
            if len(idx) < 2:
                continue
            y0 = head_h + idx[0] * row_h + row_h / 2
            y1 = head_h + idx[-1] * row_h + row_h / 2
            cells.append(Cell(
                id=make_id("bridge", instance, conn.ref, str(g)), parent=group_id, value="",
                style=style("rounded=0", fillColor="#000000", strokeColor="#000000", connectable=0,
                            movable=0, resizable=0, deletable=0, selectable=0),
                # bornier : dans la colonne du nom (les deux côtés reçoivent des fils) ; sinon à droite
                geometry=Geometry(round((sum(widths[:2]) - 8 * k) if bornier else (table_w + 3 * k), 1),
                                  round(y0 - 1.5 * k, 1), round(4 * k, 1),
                                  round(y1 - y0 + 3 * k, 1)),
                data={"wab_type": "bridge", "wab_bridge": f"{ref}/{'-'.join(members)}"}))

    caption = ctype.label
    if conn.function:
        caption += f"<br><i>{conn.function}</i>"
    cells.append(Cell(
        id=make_id("caption", instance, conn.ref), parent=group_id, value=caption,
        style=style("text", html=1, align="center", verticalAlign="top", fontSize=round(10 * k, 1),
                    whiteSpace="wrap", connectable=0, movable=0, resizable=0, deletable=0, selectable=0),
        geometry=Geometry(0, table_h + 2, table_w, cap_h - 2)))

    bridged = not bornier and any(c.data.get("wab_type") == "bridge" for c in cells)
    return ConnectorDrawing(cells, table_w + (round(10 * k, 1) if bridged else 0), total_h, group_id)
