"""Connecteurs vers les services externes (brief §9).

Une interface par service (`base`), une implémentation de simulation (`simulation`)
utilisée par défaut, et un registre (`registre`) qui choisit l'implémentation. Les
implémentations réelles viendront après les décisions du brief §14.

Ce paquet n'importe pas Django, sauf `registre`, qui lit les réglages.
"""
