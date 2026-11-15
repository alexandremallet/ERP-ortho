# Décisions D74, D76 et D78 du 15/11/2026 : heures de travail de l'assistant, aides « à la
# demande » masquées par défaut, archivage (et non effacement) de ce que l'assistant a lu.

import django.core.validators
from django.db import migrations, models

HEURES_DEBUT = [(0, '0 h (minuit)'), (1, '1 h'), (2, '2 h'), (3, '3 h'), (4, '4 h'), (5, '5 h'), (6, '6 h'), (7, '7 h'), (8, '8 h'), (9, '9 h'), (10, '10 h'), (11, '11 h'), (12, '12 h'), (13, '13 h'), (14, '14 h'), (15, '15 h'), (16, '16 h'), (17, '17 h'), (18, '18 h'), (19, '19 h'), (20, '20 h'), (21, '21 h'), (22, '22 h'), (23, '23 h')]
HEURES_FIN = [(1, '1 h'), (2, '2 h'), (3, '3 h'), (4, '4 h'), (5, '5 h'), (6, '6 h'), (7, '7 h'), (8, '8 h'), (9, '9 h'), (10, '10 h'), (11, '11 h'), (12, '12 h'), (13, '13 h'), (14, '14 h'), (15, '15 h'), (16, '16 h'), (17, '17 h'), (18, '18 h'), (19, '19 h'), (20, '20 h'), (21, '21 h'), (22, '22 h'), (23, '23 h'), (24, '24 h (minuit)')]


class Migration(migrations.Migration):

    dependencies = [
        ('assistant', '0004_boite_reception'),
    ]

    operations = [
        migrations.AlterField(
            model_name='parametresia',
            name='conservation_jours',
            field=models.PositiveIntegerField(default=30, help_text="Au bout de 30 jours, ce que l'assistant a lu est rangé dans les archives du journal ; rien n'est effacé.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(3650)], verbose_name='Ranger dans les archives au bout de (jours)'),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='heure_debut',
            field=models.PositiveSmallIntegerField(choices=HEURES_DEBUT, default=18, help_text="Heure où l'ordinateur de la maison est allumé.", verbose_name="L'assistant travaille à partir de"),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='heure_fin',
            field=models.PositiveSmallIntegerField(choices=HEURES_FIN, default=20, help_text="Heure où l'ordinateur de la maison s'éteint. Même heure de début et de fin : à toute heure.", verbose_name="jusqu'à"),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='a_toute_heure',
            field=models.BooleanField(default=False, help_text="À cocher si l'ordinateur de l'assistant reste allumé jour et nuit : les heures ci-dessus ne comptent plus.", verbose_name='Travailler à toute heure'),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='injoignable_depuis',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='reprise_le',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='parametresia',
            name='aides_a_la_demande',
            field=models.BooleanField(default=False, help_text="Éteint (conseillé) : l'assistant travaille seul sur ce qui arrive et vous n'avez rien à lui demander. Allumé : des boutons « Demander à l'assistant » apparaissent aussi dans certains écrans.", verbose_name="Afficher aussi les aides à la demande (coller un e-mail, photo de l'agenda, reformuler…)"),
        ),
        migrations.AddField(
            model_name='demandeia',
            name='essai_force',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='demandeia',
            name='archivee_le',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
