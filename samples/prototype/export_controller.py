import pandas as pd
import numpy as np

import sys
import os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import xml.etree.ElementTree as ET
from xml.dom import minidom
import uuid
from typing import List

from PyQt6 import QtGui,QtCore,QtWidgets

from model.base_objects import ConnectorObject,Net,Workspace

class ExportController(QtCore.QObject):


    def __init__(self,view: QtWidgets.QMainWindow,**opts):
        
        super().__init__()
        self.view = view
        self.workspace = None
        self.optsDict = {
                        ("File import setting","Use latest files as working folder"): "latest_import",
                        ("File import setting","Set working folder")                : "custom_folder"
                        }
        self.opts = {
                        "custom_folder"  :  "",
                        "latest_import"  : True
                    }
        if opts:
            self.updateOptions(**opts)

    
    @property
    def defaultAdress(self):
        if self.opts['latest_import']:
            return self.view.latest_dir
        else:
            if self.opts['custom_folder']:
                return self.opts['custom_folder']
            else:
                return self.view.default_dir
        
    def updateOptions(self,opts):

        self.opts.update({self.optsDict[key]:item for key,item in opts["Import settings"].items()})

    def save_to_json(self,workspace:Workspace):
        
        self.workspace=workspace
        
    def save_workspace(self,workspace:Workspace):
        self.workspace=workspace
        path, _ = QtWidgets.QFileDialog.getSaveFileName(  self.view,
                                                "Save Workspace",
                                                self.defaultAdress,
                                                "Workspace (*.json)"
                                            )
        if path:
            self.workspace.save(path)
            
            
    


# =========================
# RENDER CONFIG
# =========================
class ConnectorRenderConfig:

    def __init__(
                    self,
                    mode="SINGLE_COLUMN",       # SINGLE_COLUMN / TWO_COLUMNS
                    ordering="INCREMENTAL",     # INCREMENTAL / ODD_EVEN
                    pin_position="LEFT"         # LEFT / RIGHT
                ):
        self.mode = mode
        self.ordering = ordering
        self.pin_position = pin_position



# =========================
# DRAW.IO EXPORTER
# =========================
class DrawIOExporter:

    def __init__(self):

        self.root = None

        # Layout
        self.COL_WIDTH = 80
        self.ROW_HEIGHT = 22
        self.HEADER_HEIGHT = 30

        self.START_X = 100
        self.START_Y = 100
        self.TABLE_SPACING_X = 350
        self.TABLE_SPACING_Y = 250

    # =========================
    # UTIL
    # =========================

    def _gen_id(self):
        return f"id_{uuid.uuid4().hex[:8]}"

    def _safe_int(self, value):
        try:
            return int(value)
        except:
            return 0

    # =========================
    # XML BASE
    # =========================

    def _create_base(self):
        
        
        '''<object label="J1" code_FAY="6006200.000" fabricant="TE connectivity" n_pins="34" id="m_dxeRHbL6cT-NEnoDE0-1">
            <mxCell style="shape=table;startSize=30;container=1;collapsible=0;childLayout=tableLayout;flipH=0;flipV=0;direction=east;" parent="1" vertex="1">
            <mxGeometry x="246.05999999999995" y="364.16999999999996" width="433.53999999999996" height="70.57" as="geometry" />
            </mxCell>
        </object>'''
        graph = ET.Element("mxGraphModel")
        root = ET.SubElement(graph, "root")

        ET.SubElement(root, "mxCell", id="0")
        ET.SubElement(root, "mxCell", id="1", parent="0")

        self.root = root
        return graph

    # =========================
    # EXPORT ENTRY
    # =========================

    def export(self, connectors, filepath, config: ConnectorRenderConfig):

        graph = self._create_base()

        for i, connector in enumerate(connectors):

            x = self.START_X + (i % 3) * self.TABLE_SPACING_X
            y = self.START_Y + (i // 3) * self.TABLE_SPACING_Y

            self._add_connector(connector, x, y, config)

        tree_text = ET.tostring(graph)
        xmlstr = minidom.parseString(tree_text).toprettyxml(indent="    ")
        print(xmlstr)
        file=filepath+"lib.xml"
        with open(file,mode='w',encoding='utf-8') as f:
            f.write(xmlstr)


    # =========================
    # CONNECTOR
    # =========================

    def _add_connector(self, connector, x, y, config):

        rows = self._generate_rows(connector, config)

        n_cols = len(rows[0]) if rows else 2

        total_width = n_cols * self.COL_WIDTH
        total_height = self.HEADER_HEIGHT + len(rows) * self.ROW_HEIGHT

        table_id = self._gen_id()

        table = ET.SubElement(
            self.root,
            "mxCell",
            id=table_id,
            value=connector.name,
            style   =   "shape=table;"+
                        "startSize=30;"+
                        "container=1;"+
                        "collapsible=0;"
                        "childLayout=tableLayout;",
            vertex="1",
            parent="1"
        )

        ET.SubElement(
            table,
            "mxGeometry",
            x=str(x),
            y=str(y),
            width=str(total_width),
            height=str(total_height),
            as_="geometry"
        )

        # rows
        for i, row_data in enumerate(rows):
            self._add_row(table_id, row_data, i)

    # =========================
    # ROW GENERATION CORE
    # =========================

    def _generate_rows(self, connector, config):

        pins = sorted(connector.pins, key=lambda p: self._safe_int(p.pin_number))

        # fallback sécurité
        if config.mode == "TWO_COLUMNS" and len(pins) % 2 != 0:
            config.mode = "SINGLE_COLUMN"

        # =========================
        # SINGLE COLUMN
        # =========================
        if config.mode == "SINGLE_COLUMN":

            rows = []

            for p in pins:
                pin = p.pin_number
                name = p.name or ""

                if config.pin_position == "LEFT":
                    rows.append([pin, name])
                else:
                    rows.append([name, pin])

            return rows

        # =========================
        # TWO COLUMNS
        # =========================

        if config.ordering == "INCREMENTAL":

            half = len(pins) // 2
            left = pins[:half]
            right = pins[half:]

        elif config.ordering == "ODD_EVEN":

            left = [p for p in pins if self._safe_int(p.pin_number) % 2 == 1]
            right = [p for p in pins if self._safe_int(p.pin_number) % 2 == 0]

        else:
            return []

        # build rows
        rows = []

        for l, r in zip(left, right):

            values = [
                l.pin_number,
                l.name or "",
                r.name or "",
                r.pin_number
            ]

            if config.pin_position == "RIGHT":
                values = list(reversed(values))

            rows.append(values)

        return rows

    # =========================
    # ROW XML
    # =========================

    def _add_row(self, table_id, row_data, index):

        row_id = self._gen_id()

        n_cols = len(row_data)

        row = ET.SubElement(
            self.root,
            "mxCell",
            id=row_id,
            style=  "shape=tableRow;"+
                    "horizontal=0;"+
                    "startSize=0;"+
                    "wimlaneHead=0;"+
                    "swimlaneBody=0;"+
                    "top=0;"+
                    "left=0;"+
                    "bottom=0;"+
                    "right=0;"+
                    "collapsible=0;"+
                    "dropTarget=0;"+
                    "fillColor=none;"+
                    "points=[[0,0.5],[1,0.5]];"+
                    "portConstraint=eastwest;",
            vertex="1",
            parent=table_id
        )

        ET.SubElement(
            row,
            "mxGeometry",
            y=str(self.HEADER_HEIGHT + index * self.ROW_HEIGHT),
            width=str(n_cols * self.COL_WIDTH),
            height=str(self.ROW_HEIGHT),
            as_="geometry"
        )

        x_offset = 0

        for value in row_data:
            self._add_cell(row_id, value, x_offset)
            x_offset += self.COL_WIDTH

    # =========================
    # CELL XML
    # =========================

    def _add_cell(self, row_id, value, x):

        cell_id = self._gen_id()

        cell = ET.SubElement(
            self.root,
            "mxCell",
            id=cell_id,
            value=str(value),
            style=  "shape=partialRectangle;"+
                    "html=1;"+
                    "whiteSpace=wrap;"+
                    "connectable=0;"+
                    "overflow=hidden;"+
                    "fillColor=none;"+
                    "top=0;"+
                    "left=0;"+
                    "bottom=0;"+
                    "right=0;"+
                    "pointerEvents=1;",
            vertex="1",
            parent=row_id
        )

        geo = ET.SubElement(
            cell,
            "mxGeometry",
            x=str(x),
            width=str(self.COL_WIDTH),
            height=str(self.ROW_HEIGHT),
            as_="geometry"
        )

        ET.SubElement(
            geo,
            "mxRectangle",
            width=str(self.COL_WIDTH),
            height=str(self.ROW_HEIGHT),
            as_="alternateBounds"
        )



def build_sample_harness():


    J1 = ConnectorObject("J1")

    # IMPORTANT: ordre croissant exact
    J1.add_pin("1", "+Vcc")
    J1.add_pin("2", "+Vcc")
    J1.add_pin("3", "NC")
    J1.add_pin("4", "0V")
    J1.add_pin("5", "0V")
    J1.add_pin("6", "keying")

    return J1



if __name__ == "__main__":
    
    
    
    J1 = build_sample_harness()
    connectors = build_sample_harness()

    exporter = DrawIOExporter()
    

    # =========================
    # 1. SINGLE COLUMN
    # =========================
    cfg1 = ConnectorRenderConfig(
        mode="SINGLE_COLUMN",
        ordering="INCREMENTAL",
        pin_position="LEFT"
    )

    exporter.export([J1], "molex_single.xml", cfg1)


    # =========================
    # 2. TWO_COLUMNS + INCREMENTAL
    # =========================
    cfg2 = ConnectorRenderConfig(
        mode="TWO_COLUMNS",
        ordering="INCREMENTAL",
        pin_position="LEFT"
    )

    exporter.export([J1], "molex_2xN_incremental.xml", cfg2)


    # =========================
    # 3. TWO_COLUMNS + ODD_EVEN
    # =========================
    cfg3 = ConnectorRenderConfig(
        mode="TWO_COLUMNS",
        ordering="ODD_EVEN",
        pin_position="LEFT"
    )

    exporter.export([J1], "molex_2xN_oddeven.xml", cfg3)

    print("✅ fichiers générés")
