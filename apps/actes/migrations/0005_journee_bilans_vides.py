"""Journée de visite (décisions D75 et D88 du 15/11/2026).

- Visite : demi-journée facultative (matin, après-midi), information d'organisation.
- Demande : carte Vitale notée avant le bilan ; ordonnance scannée d'un « bilan vide ».
- Paramètres des demandes : l'annonce devient une proposition de passage. Les nouveaux
  textes par défaut remplacent les anciens SEULEMENT s'ils n'ont pas été modifiés.
"""
import django.db.models.deletion
from django.db import migrations, models

# Copie figée des textes (une migration ne dépend pas du code qui évolue).
ANCIENS = {
    "objet_annonce": "Visite de l'orthophoniste le {date_visite} – {lieu}",
    "introduction_annonce": (
        "Bonjour,\n\n"
        "Je viendrai à {lieu} le {date_visite} pour réaliser les bilans orthophoniques "
        "demandés. Pour chaque patient ci-dessous, merci de préparer les pièces indiquées :"
    ),
}
NOUVEAUX = {
    "objet_annonce": "Proposition de passage de l'orthophoniste le {jour_visite} – {lieu}",
    "introduction_annonce": (
        "Bonjour,\n\n"
        "Pour les bilans orthophoniques que vous m'avez demandés, je vous propose de passer "
        "à {lieu} le {jour_visite}{creneau}. Pouvez-vous me confirmer que ce moment vous "
        "convient, ou m'en proposer un autre ?\n\n"
        "Pour chaque patient, merci de préparer les pièces indiquées :"
    ),
}


def textes_par_defaut(apps, schema_editor):
    """Textes jamais modifiés : nouvelle valeur par défaut. Textes modifiés : inchangés."""
    Parametres = apps.get_model("actes", "ParametresDemandes")
    for parametres in Parametres.objects.all():
        changes = [nom for nom, ancien in ANCIENS.items()
                   if getattr(parametres, nom) == ancien]
        for nom in changes:
            setattr(parametres, nom, NOUVEAUX[nom])
        if changes:
            parametres.save(update_fields=changes)


def textes_d_avant(apps, schema_editor):
    Parametres = apps.get_model("actes", "ParametresDemandes")
    for parametres in Parametres.objects.all():
        changes = [nom for nom, nouveau in NOUVEAUX.items()
                   if getattr(parametres, nom) == nouveau]
        for nom in changes:
            setattr(parametres, nom, ANCIENS[nom])
        if changes:
            parametres.save(update_fields=changes)


class Migration(migrations.Migration):

    dependencies = [
        ('actes', '0004_acces_direct_propose'),
        ('documents', '0003_modeles_messages'),
    ]

    operations = [
        migrations.AddField(
            model_name='demande',
            name='carte_vitale_lue',
            field=models.BooleanField(default=False, editable=False, verbose_name='carte Vitale lue (notée avant le bilan)'),
        ),
        migrations.AddField(
            model_name='demande',
            name='photo_ordonnance',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='documents.document', verbose_name='ordonnance scannée (patient à identifier)'),
        ),
        migrations.AddField(
            model_name='parametresdemandes',
            name='creneau_apres_midi',
            field=models.CharField(default="dans l'après-midi", max_length=120, verbose_name="moment : l'après-midi"),
        ),
        migrations.AddField(
            model_name='parametresdemandes',
            name='creneau_matin',
            field=models.CharField(default='dans la matinée', max_length=120, verbose_name='moment : le matin'),
        ),
        migrations.AddField(
            model_name='parametresdemandes',
            name='invitation_ordonnances',
            field=models.TextField(default='Si vous avez déjà les ordonnances, vous pouvez me les envoyer dès maintenant en réponse à ce message (photo ou PDF en pièce jointe) : je les vérifierai avant ma venue, ce qui laisse le temps de faire corriger une ordonnance si besoin.', verbose_name='invitation à envoyer les ordonnances en réponse'),
        ),
        migrations.AddField(
            model_name='parametresdemandes',
            name='ligne_autre_un',
            field=models.CharField(default='- Et un autre patient, dont merci de me donner le nom : {pieces}.', max_length=300, verbose_name="ligne d'un patient pas encore nommé ({pieces})"),
        ),
        migrations.AddField(
            model_name='parametresdemandes',
            name='ligne_autres',
            field=models.CharField(default='- Et {nombre} autres patients, dont merci de me donner les noms : {pieces}.', max_length=300, verbose_name='ligne des patients pas encore nommés ({nombre}, {pieces})'),
        ),
        migrations.AddField(
            model_name='visite',
            name='demi_journee',
            field=models.CharField(blank=True, choices=[('', 'Sans préciser'), ('matin', 'Matin'), ('apres_midi', 'Après-midi')], default='', max_length=10, verbose_name='demi-journée'),
        ),
        migrations.AlterField(
            model_name='parametresdemandes',
            name='introduction_annonce',
            field=models.TextField(default="Bonjour,\n\nPour les bilans orthophoniques que vous m'avez demandés, je vous propose de passer à {lieu} le {jour_visite}{creneau}. Pouvez-vous me confirmer que ce moment vous convient, ou m'en proposer un autre ?\n\nPour chaque patient, merci de préparer les pièces indiquées :", verbose_name='introduction ({jour_visite}, {creneau}, {lieu})'),
        ),
        migrations.AlterField(
            model_name='parametresdemandes',
            name='objet_annonce',
            field=models.CharField(default="Proposition de passage de l'orthophoniste le {jour_visite} – {lieu}", max_length=200, verbose_name="objet de l'annonce ({jour_visite}, {lieu})"),
        ),
        migrations.RunPython(textes_par_defaut, textes_d_avant),
    ]
