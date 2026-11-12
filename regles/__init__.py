"""Règles de gestion pures (brief §7 et §11 « Règles de facturation »).

Aucun accès à Django, à la base, au réseau ni à l'horloge : chaque fonction reçoit
des faits (dataclasses gelées) et rend un résultat. Aucune constante métier : tarifs,
indemnités, taux et délais arrivent dans une ``GrilleTarifaire`` passée en argument.
"""
