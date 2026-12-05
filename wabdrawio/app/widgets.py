"""Petits utilitaires d'interface, sans dépendance à QtWebEngine (dialogues testables seuls)."""
from __future__ import annotations

from PyQt6 import QtWidgets


def fit_buttons(dialog: QtWidgets.QWidget, margin: int = 36) -> int:
    """Largeur minimale de chaque bouton d'après son texte (le thème ajoute des marges que
    la taille calculée par Qt ne compte pas toujours : texte tronqué) ; renvoie leur somme."""
    total = 0
    for button in dialog.findChildren(QtWidgets.QPushButton):
        width = button.fontMetrics().horizontalAdvance(button.text().replace("&", "")) + margin
        button.setMinimumWidth(max(button.minimumWidth(), width))
        total += button.minimumWidth()
    return total
