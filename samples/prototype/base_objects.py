
# model/base_objects.py
from __future__ import annotations
from PyQt6 import QtCore, QtGui
from collections import OrderedDict


import numpy as np
import pandas as pd
import json

from dataclasses import dataclass,field
from typing import Optional,List

import pyqtgraph as pg
import pyqtgraph.parametertree as ptree

import sys
import os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))




from ressources.custom_items import itemType
from model.tree_item import TreeItem



@dataclass
class Cell:
    value: str = ""
    col_index: int = 0
    
    # Optionnel (utile pour draw.io ou Excel)
    width: Optional[float] = None
    style: Optional[dict] = field(default_factory=dict)


@dataclass
class Row:
    row_index: int = 0
    cells: List[Cell] = field(default_factory=list)
    
    # Optionnel
    height: Optional[float] = None


@dataclass
class Column:
    col_index: int
    width: Optional[float] = None




@dataclass
class Table:
    
    
    title: str = "Table"
    rows: List[Row]         = field(default_factory=list)
    columns: List[Column]   = field(default_factory=list)
    id: Optional[str]       = None
    # Métadonnées utiles
    n_cols: Optional[int]   = None
    
    # Layout (optionnel)
    x: float = 0
    y: float = 0
    width: Optional[float]  = None
    height: Optional[float] = None
    style: Optional[dict]   = None

        
    def get_cell(self, row_idx: int, col_idx: int) -> Optional[Cell]:
        for row in self.rows:
            if row.row_index == row_idx:
                for cell in row.cells:
                    if cell.col_index == col_idx:
                        return cell
        return None




class PinObject:

    def __init__(self, connector: 'ConnectorObject', pin_number: str, name: str = None):
        self.connector = connector

        # identité
        self.pin_number = pin_number
        self.name = name or pin_number

        # électrique / logique
        self.net = None           # nom du signal (CAN_H, VCC...)
        self.direction = None     # IN / OUT / BIDIR
        self.unit = None          # optionnel

        # connexions
        self.connections = []     # autres PinObject liés

        # pipeline type signal (hérité de ton modèle)
        self.pipeline = []        # ex: mapping, renommage, etc.

        # analyses / checks
        self.analyses = []

        # UI
        self.visible = True
        self.is_selected = False

    def connect_to(self, other_pin):
        if other_pin not in self.connections:
            self.connections.append(other_pin)
            other_pin.connections.append(self)



class Net:

    def __init__(self, name: str):
        self.name = name
        self.pins: list[PinObject] = []

    def add_pin(self, pin: PinObject):
        if pin not in self.pins:
            self.pins.append(pin)
            pin.net = self



class Harness:

    def __init__(self):
        self.connectors: list[ConnectorObject] = []
        self.nets: list[Net] = []

    def add_connector(self, connector):
        self.connectors.append(connector)

    def add_net(self, net):
        self.nets.append(net)


class ConnectorObject:

    def __init__(self, name: str):
        self.name = name

        # pins physiques
        self.pins: list[PinObject] = []

        # propriétés
        self.reference = None      # ex: J1, X3
        self.description = None
        self.connector_type = None

        # état UI
        self.is_selected = False

    def add_pin(self, pin_number: str, name: str = None):
        pin = PinObject(self, pin_number, name)
        self.pins.append(pin)
        return pin

    def get_pin(self, pin_number: str):
        for p in self.pins:
            if p.pin_number == pin_number:
                return p
        return None


class Workspace:

    def __init__(self):
        self.files = []  # list[FileObject]
        self.reference_signal = None

    def add_file(self, file_obj):
        self.files.append(file_obj)

    def set_reference_signal(self, signal : SignalObject):
        # désactiver l’ancienne référence
        if self.reference_signal is not None:
            self.reference_signal.is_reference = False

        self.reference_signal = signal

        if signal is not None:
            signal.is_reference = True

    def to_dict(self):
        return {
                "version": "1.0",
                "workspace": {
                            "files": [f.to_dict() for f in self.files]
                            }
                }


    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            export=self.to_dict()
            json.dump(export, f, indent=2)

    @staticmethod
    def load(path, filter_factory):

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        ws = Workspace()
        file_names=[]
        for file_data in data["workspace"]["files"]:

            file_obj = FileObject.from_dict(file_data, filter_factory)
            ws.add_file(file_obj)
            file_names.append(file_obj.name)

        # Après avoir créé tous les FileObject et SignalObject,
        # on peut résoudre les références différées (ex: diff_external)
        for file_obj in ws.files:
            for sig in file_obj.signals:
                for analysis in sig.analyses:
                    #! analysis.id = data["id"] <= il faut recharger l'id sauvegardé
                    if analysis.action_type.name == "DIFF_EXT":
                        ref_file =  [   file for file in ws.files if
                                        file.name == analysis.params['reference_file']][0]
                        analysis.resolve_reference({s.name: s for s in ref_file.signals})

        return ws


@dataclass(frozen=True)
class SelectionContext:
    role:               itemType
    signal:             SignalObject
    filter_id:          Optional[str] = None
    analysis_id:        Optional[str] = None
    #! à supprimer
    derived_index:      Optional[int] = None
    item:               Optional[TreeItem] = None
    #! à supprimer
    
    def get_filter(self):
        return self.signal.get_filter_by_id(self.filter_id)

    def get_analysis(self):
        return self.signal.get_analysis_by_id(self.analysis_id)
