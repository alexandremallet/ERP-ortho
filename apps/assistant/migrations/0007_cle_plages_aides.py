# Décisions du 22/11/2026 (réponses aux questions 39 et 40) :
# - D120 : la clé du modèle payant se range dans le coffre de Windows ; la base ne garde que
#   la date de l'enregistrement (jamais la clé) ;
# - D121 : deux plages de travail pour l'ordinateur de la maison, 18 h – 20 h et 23 h – 6 h
#   (la seconde facultative) ;
# - D122 : les aides à la demande sont affichées par défaut.
# L'installation existante reçoit les mêmes valeurs (migration de données).

from django.db import migrations, models

HEURES_DEBUT = [(0, '0 h (minuit)'), (1, '1 h'), (2, '2 h'), (3, '3 h'), (4, '4 h'), (5, '5 h'), (6, '6 h'), (7, '7 h'), (8, '8 h'), (9, '9 h'), (10, '10 h'), (11, '11 h'), (12, '12 h'), (13, '13 h'), (14, '14 h'), (15, '15 h'), (16, '16 h'), (17, '17 h'), (18, '18 h'), (19, '19 h'), (20, '20 h'), (21, '21 h'), (22, '22 h'), (23, '23 h')]
HEURES_FIN = [(1, '1 h'), (2, '2 h'), (3, '3 h'), (4, '4 h'), (5, '5 h'), (6, '6 h'), (7, '7 h'), (8, '8 h'), (9, '9 h'), (10, '10 h'), (11, '11 h'), (12, '12 h'), (13, '13 h'), (14, '14 h'), (15, '15 h'), (16, '16 h'), (17, '17 h'), (18, '18 h'), (19, '19 h'), (20, '20 h'), (21, '21 h'), (22, '22 h'), (23, '23 h'), (24, '24 h (minuit)')]


def appliquer_decisions(apps, schema_editor):
    """Réglages existants : 18 h – 20 h et 23 h – 6 h (D121), aides affichées (D122)."""
    ParametresIA = apps.get_model("assistant", "ParametresIA")
    ParametresIA.objects.update(heure_debut=18, heure_fin=20, heure_debut_2=23, heure_fin_2=6,
                                a_toute_heure=False, aides_a_la_demande=True)


class Migration(migrations.Migration):

    dependencies = [
        ('assistant', '0006_modele_payant'),
    ]

    operations = [
        migrations.AlterField(
            model_name='parametresia',
            name='heure_debut',
            field=models.PositiveSmallIntegerField(choices=HEURES_DEBUT, default=18, help_text="Début de la première plage : l'ordinateur de la maison peut travailler.", verbose_name="L'assistant travaille de"),
        ),
        migrations.AlterField(
            model_name='parametresia',
            name='heure_fin',
            field=models.PositiveSmallIntegerField(choices=HEURES_FIN, default=20, help_text='Fin de la première plage. Même heure de début et de fin : à toute heure.', verbose_name='à'),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='heure_debut_2',
            field=models.PositiveSmallIntegerField(blank=True, choices=HEURES_DEBUT, default=23, help_text="Seconde plage, par exemple la nuit. Choisir « aucune » pour n'en garder qu'une.", null=True, verbose_name='et aussi de (facultatif)'),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='heure_fin_2',
            field=models.PositiveSmallIntegerField(blank=True, choices=HEURES_FIN, default=6, help_text='Fin de la seconde plage ; elle peut passer minuit (de 23 h à 6 h).', null=True, verbose_name='à'),
        ),
        migrations.AlterField(
            model_name='parametresia',
            name='aides_a_la_demande',
            field=models.BooleanField(default=True, help_text="Coché : des boutons « Demander à l'assistant » apparaissent dans certains écrans. Décoché : ils sont cachés, l'assistant travaille seul sur ce qui arrive.", verbose_name="Afficher aussi les aides à la demande (coller un e-mail, photo de l'agenda, reformuler…)"),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='cle_enregistree_le',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='clé du modèle payant enregistrée le'),
        ),
        migrations.RunPython(appliquer_decisions, migrations.RunPython.noop),
    ]
