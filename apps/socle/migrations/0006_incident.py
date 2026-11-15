import apps.socle.horloge
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('socle', '0005_mise_en_route_masquee'),
    ]

    operations = [
        migrations.CreateModel(
            name='Incident',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('horodatage', models.DateTimeField(db_index=True, default=apps.socle.horloge.maintenant)),
                ('origine', models.CharField(choices=[('page', 'Une page du logiciel'), ('entretien', "L'entretien automatique"), ('travailleur', "L'assistant, en arrière-plan"), ('autre', 'Autre')], default='autre', max_length=20)),
                ('chemin', models.CharField(blank=True, max_length=255)),
                ('methode', models.CharField(blank=True, max_length=10)),
                ('vue', models.CharField(blank=True, max_length=150)),
                ('type_exception', models.CharField(blank=True, max_length=200)),
                ('pile', models.TextField(blank=True)),
                ('version', models.CharField(blank=True, max_length=80, verbose_name='version du logiciel')),
                ('vu', models.BooleanField(db_index=True, default=False)),
                ('vu_le', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'verbose_name': 'incident',
                'ordering': ['-horodatage', '-id'],
            },
        ),
    ]
