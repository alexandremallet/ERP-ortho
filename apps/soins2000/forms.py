"""Formulaires de Soins 2000. Aucun champ ne porte le code porteur de la carte CPS."""
from django import forms


class RejetForm(forms.Form):
    motif = forms.CharField(
        label="Motif du rejet", max_length=2000, strip=True,
        widget=forms.Textarea(attrs={"rows": 2, "autocomplete": "off"}),
        error_messages={"required": "Le motif du rejet est obligatoire."},
    )


class FiltreForm(forms.Form):
    statut = forms.ChoiceField(label="Statut", required=False)

    def __init__(self, *args, choix=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["statut"].choices = list(choix)
