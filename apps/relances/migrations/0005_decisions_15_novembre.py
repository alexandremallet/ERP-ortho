"""Décisions de l'utilisateur du 15/11/2026 (D91, D93).

Schéma :
- calendrier de relance propre au notaire et délai avant le courrier de la déclaration
  de créance (``ParametresRelances``) ;
- réponse du notaire et courrier de la déclaration (``DeclarationCreance``) ;
- relances du cycle repris de zéro avec le notaire (``Relance.succession``), la
  contrainte « une relance active par étape » devient « par étape et par cycle » ;
- objet de la déclaration avec la référence « NOM Prénom – n° de facture ».

Données (bases existantes) : les valeurs par défaut des nouveaux réglages sont posées ;
l'objet de la déclaration resté à l'ancien texte par défaut prend le nouveau ; un objet
modifié à la main sans {reference} la reçoit à la fin (elle est désormais obligatoire).
"""
import apps.relances.models
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

ANCIEN_OBJET = "Succession de {defunt}, décédé(e) le {date_deces} — déclaration de créance"
NOUVEL_OBJET = "Déclaration de créance à la succession — {reference} — décès le {date_deces}"


def objet_avec_reference(apps, schema_editor):
    """Les nouveaux réglages (calendrier du notaire, délai de 7 jours) reçoivent leur
    valeur par défaut par ``AddField`` ; ici, seulement l'objet de la déclaration."""
    Parametres = apps.get_model("relances", "ParametresRelances")
    for parametres in Parametres.objects.all():
        objet = parametres.objet_declaration or ""
        if objet == ANCIEN_OBJET:
            parametres.objet_declaration = NOUVEL_OBJET
        elif "{reference}" not in objet:
            parametres.objet_declaration = (objet.rstrip() + " — {reference}")[:200]
        else:
            continue
        parametres.save(update_fields=["objet_declaration"])


def revenir(apps, schema_editor):
    Parametres = apps.get_model("relances", "ParametresRelances")
    Parametres.objects.filter(objet_declaration=NOUVEL_OBJET).update(
        objet_declaration=ANCIEN_OBJET)


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0002_parametres_messagerie'),
        ('relances', '0004_decisions_14_novembre'),
    ]

    operations = [
        migrations.AddField(
            model_name='parametresrelances',
            name='calendrier_notaire',
            field=models.JSONField(default=apps.relances.models.calendrier_notaire_defaut, help_text='Comme le calendrier ; « jour » = jours après la déclaration de créance.', validators=[apps.relances.models.valider_calendrier], verbose_name='calendrier de relance du notaire'),
        ),
        migrations.AddField(
            model_name='parametresrelances',
            name='delai_courrier_declaration_jours',
            field=models.PositiveIntegerField(default=7, validators=[django.core.validators.MinValueValidator(1)], verbose_name="courrier au notaire s'il n'a pas répondu après (jours)"),
        ),
        migrations.AlterField(
            model_name='parametresrelances',
            name='objet_declaration',
            field=models.CharField(default='Déclaration de créance à la succession — {reference} — décès le {date_deces}', max_length=200, validators=[apps.relances.models.valider_objet_declaration], verbose_name='déclaration de créance à la succession : objet'),
        ),
        migrations.AddField(
            model_name='declarationcreance',
            name='reponse_recue_le',
            field=models.DateField(blank=True, null=True, verbose_name='réponse du notaire reçue le'),
        ),
        migrations.AddField(
            model_name='declarationcreance',
            name='courrier_document',
            field=models.ForeignKey(blank=True, help_text="Lettre envoyée par courrier, faute de réponse du notaire à l'e-mail.", null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='documents.document'),
        ),
        migrations.AddField(
            model_name='declarationcreance',
            name='courrier_date_lettre',
            field=models.DateField(blank=True, null=True, verbose_name='date de la lettre du courrier'),
        ),
        migrations.AddField(
            model_name='declarationcreance',
            name='courrier_envoye_le',
            field=models.DateTimeField(blank=True, null=True, verbose_name='courrier envoyé le'),
        ),
        migrations.AddField(
            model_name='relance',
            name='succession',
            field=models.BooleanField(default=False, verbose_name='relance au notaire (succession)'),
        ),
        migrations.RemoveConstraint(
            model_name='relance',
            name='une_relance_active_par_etape',
        ),
        migrations.AddConstraint(
            model_name='relance',
            constraint=models.UniqueConstraint(condition=models.Q(models.Q(('statut', 'annulee'), _negated=True), models.Q(('etape', 'rappel'), _negated=True)), fields=('facture', 'etape', 'succession'), name='une_relance_active_par_etape'),
        ),
        migrations.RunPython(objet_avec_reference, revenir),
    ]
