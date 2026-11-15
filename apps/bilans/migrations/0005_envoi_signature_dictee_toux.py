"""Décisions du 15/11/2026 (D82, D83, D84, D86).

- D83 : cases « envoyer le compte rendu » mémorisées sur le bilan, contacts ajoutés par
  « Autre destinataire ».
- D86 : image de la signature (document rangé dans le dossier des données).
- D82 : réglage « Proposer la dictée des notes », désactivé par défaut.
- D84 : version 3 du schéma (toux directe et toux secondaire séparées). Les comptes rendus
  EN COURS passent en version 3, qui garde tous les codes de la version 2 (l'ancien choix
  « Toux : directe / secondaire » y reste lisible, à remplacer) ; les comptes rendus
  finalisés ou envoyés gardent leur version (leur PDF est archivé).
"""
import django.db.models.deletion
from django.db import migrations, models


def passer_les_brouillons_en_v3(apps, schema_editor):
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    BilanDeglutition.objects.filter(version_schema=2, bilan__statut="brouillon").update(
        version_schema=3)


def revenir_en_v2(apps, schema_editor):
    """Retour arrière : seuls les brouillons sans les nouveaux choix redeviennent v2."""
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    for deglutition in BilanDeglutition.objects.filter(version_schema=3,
                                                       bilan__statut="brouillon"):
        texte = str(deglutition.donnees)
        if "toux_directe" not in texte and "toux_secondaire" not in texte:
            deglutition.version_schema = 2
            deglutition.save(update_fields=["version_schema"])


class Migration(migrations.Migration):

    dependencies = [
        ('bilans', '0004_notes_dictees'),
        ('documents', '0003_modeles_messages'),
    ]

    operations = [
        migrations.AddField(
            model_name='bilan',
            name='destinataires_ajoutes',
            field=models.JSONField(blank=True, default=list, editable=False, verbose_name='destinataires ajoutés'),
        ),
        migrations.AddField(
            model_name='bilan',
            name='envois_choisis',
            field=models.JSONField(blank=True, default=None, editable=False, null=True, verbose_name='envois choisis'),
        ),
        migrations.AddField(
            model_name='parametresbilans',
            name='image_signature',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='documents.document', verbose_name='image de la signature'),
        ),
        migrations.AddField(
            model_name='parametresbilans',
            name='proposer_dictee',
            field=models.BooleanField(default=False, help_text="Affiche, en haut du bilan, une zone de notes libres (tapées ou dictées) que l'assistant peut lire pour cocher les cases à votre place.", verbose_name='Proposer la dictée des notes'),
        ),
        migrations.AlterField(
            model_name='bilandeglutition',
            name='version_schema',
            field=models.PositiveIntegerField(default=3, editable=False, verbose_name='version du schéma'),
        ),
        migrations.RunPython(passer_les_brouillons_en_v3, revenir_en_v2),
    ]
