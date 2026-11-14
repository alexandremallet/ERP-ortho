from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('socle', '0004_mot_de_passe_facultatif'),
    ]

    operations = [
        migrations.AddField(
            model_name='parametrescabinet',
            name='mise_en_route_masquee',
            field=models.BooleanField(default=False, verbose_name="Ne plus afficher le rappel de mise en route sur l'accueil"),
        ),
    ]
