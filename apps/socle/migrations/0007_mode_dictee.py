from django.db import migrations, models


class Migration(migrations.Migration):
    """Décision D105 : réglage de la dictée à la voix, « sur la tablette » par défaut."""

    dependencies = [
        ('socle', '0006_incident'),
    ]

    operations = [
        migrations.AddField(
            model_name='parametrescabinet',
            name='mode_dictee',
            field=models.CharField(choices=[('appareil', 'Sur la tablette'), ('en_ligne', 'En ligne, chez Google'), ('eteinte', 'Éteinte')], default='appareil', help_text='Un micro à côté de chaque champ de texte permet de dicter au lieu de taper.', max_length=10, verbose_name='Dictée à la voix'),
        ),
    ]
