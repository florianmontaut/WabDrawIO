
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List

import drawpyo as pyo
#! voir si le parser drawio peut être repris: notamment la gestion des RawMxCell
#! 

class ParsedPin:
    def __init__(self, pin, name):
        self.pin = pin
        self.name = name


class ParsedConnector:
    def __init__(self, label):
        self.label = label
        self.rows: List[List[str]] = []
        self.pins: List[ParsedPin] = []
        
    def __repr__(self):
        string_out=f'Connector {self.label}:\n'
        for row in self.rows:
            print(row)
        for pin in self.pins:
        
            string_out+=f'{pin.pin} | {pin.name}\n'
        
        return string_out


def _parse_drawio_xml(xml_string: str) -> Dict[str, ParsedConnector]:

    root = ET.fromstring(xml_string)

    connectors = {}

    # =========================
    # 1. Récupérer objets (connecteurs)
    # =========================
    object_map = {}

    for obj in root.findall(".//object"):
        object_map[obj.get("id")] = {
            "label": obj.get("label", ""),
            "data": obj
        }

    # =========================
    # 2. Récupérer toutes les cellules
    # =========================
    cells = {}

    for cell in root.findall(".//mxCell"):
        cells[cell.get("id")] = cell

    # =========================
    # 3. Identifier les tables
    # =========================
    tables = {}

    for obj_id, obj_data in object_map.items():

        obj_elem = obj_data["data"]

        cell = obj_elem.find("mxCell")

        if cell is not None:
            style = cell.get("style", "")
            if "shape=table" in style:
                tables[obj_id] = obj_data["label"]

    # =========================
    # 4. Pour chaque table → parser
    # =========================
    results = {}

    for table_id, label in tables.items():

        connector = ParsedConnector(label)

        # trouver les rows
        rows = [c for c in cells.values()  if c.get("parent") == table_id and
                                            "shape=tableRow" in c.get("style", "") ]
        # trier par Y
        #! Virer la définition du for !
        def get_y(cell):
            geo = cell.find("mxGeometry")
            return float(geo.get("y", 0)) if geo is not None else 0
        rows.sort(key=get_y)

        for row in rows:

            row_id = row.get("id")
            # récupérer cellules enfants
            row_cells = [
                            c for c in cells.values()
                            if c.get("parent") == row_id
                        ]
            # trier par X
            #! Virer la définition du for !
            def get_x(cell):
                geo = cell.find("mxGeometry")
                return float(geo.get("x", 0)) if geo is not None else 0

            row_cells.sort(key=get_x)

            row_values = [c.get("value", "") for c in row_cells]

            connector.rows.append(row_values)

        # =========================
        # 5. Reconstruction logique des pins
        # =========================

        for r in connector.rows:

            if len(r) == 2:
                # SINGLE_COLUMN
                connector.pins.append(ParsedPin(r[0], r[1]))

            elif len(r) == 4:
                # TWO_COLUMNS
                connector.pins.append(ParsedPin(r[0], r[1]))
                connector.pins.append(ParsedPin(r[3], r[2]))

        results[label] = connector

    return results



def parse_drawio_file(file_path: str):
    xml_content = Path(file_path).read_text(encoding="utf-8")
    return _parse_drawio_xml(xml_content)

if __name__ == "__main__":
    

    xml=parse_drawio_file("test_config2.drawio")
    print(xml.items())
    '''
    diagram = pyo.load_diagram("test_config2.drawio")
    for shape in diagram.shapes:

        print(shape.xml_parent_id)
        print([shape_property for shape_property in shape.attributes['style'].split(';') if "shape=" in shape_property])
        print(f"Geometry: x={shape.geometry.x}, y={shape.geometry.y}, width={shape.geometry.width}, height={shape.geometry.height}")
    '''