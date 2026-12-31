# Décision D124 du 22/11/2026 : « Autres numéros » d'une fiche de contact ou de lieu.
# Remplace l'ancienne 0004 (« second téléphone » d'un lieu, D109), jamais livrée : une base
# d'essai qui l'avait appliquée garde ses numéros, repris ici dans la liste, puis la
# colonne « telephone_2 » est retirée.

import django.db.models.deletion
from django.db import migrations, models


def reprendre_second_telephone(apps, schema_editor):
    """Base d'essai passée par l'ancienne 0004 : chaque « second téléphone » non vide
    devient un autre numéro du lieu, puis la colonne disparaît. Sans cette colonne : rien."""
    connexion = schema_editor.connection
    with connexion.cursor() as curseur:
        colonnes = [c.name for c in connexion.introspection.get_table_description(
            curseur, "referentiels_lieu")]
        if "telephone_2" not in colonnes:
            return
        curseur.execute("SELECT id, telephone_2 FROM referentiels_lieu "
                        "WHERE telephone_2 IS NOT NULL AND TRIM(telephone_2) <> ''")
        lignes = curseur.fetchall()
    from apps.referentiels.normalisation import telephone_comparable

    Numero = apps.get_model("referentiels", "NumeroTelephone")
    for lieu_id, numero in lignes:
        comparable = telephone_comparable(numero)[:20]
        if not Numero.objects.filter(lieu_id=lieu_id, comparable=comparable,
                                     archive_le__isnull=True).exists():
            Numero.objects.create(lieu_id=lieu_id, numero=numero.strip()[:30], sorte="autre",
                                  note="second numéro", comparable=comparable)
    schema_editor.execute("ALTER TABLE referentiels_lieu DROP COLUMN telephone_2")


class Migration(migrations.Migration):

    dependencies = [
        ('referentiels', '0003_canaux_et_notaire'),
    ]

    operations = [
        migrations.CreateModel(
            name='NumeroTelephone',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('archive_le', models.DateTimeField(blank=True, editable=False, null=True, verbose_name='archivé le')),
                ('cree_le', models.DateTimeField(auto_now_add=True, verbose_name='créé le')),
                ('modifie_le', models.DateTimeField(auto_now=True, verbose_name='modifié le')),
                ('sorte', models.CharField(choices=[('fixe', 'Fixe'), ('portable', 'Portable'), ('secretariat', 'Secrétariat'), ('autre', 'Autre')], default='autre', max_length=12)),
                ('numero', models.CharField(max_length=30, verbose_name='numéro')),
                ('note', models.CharField(blank=True, help_text='Par exemple « accueil de nuit », « ligne directe ».', max_length=80, verbose_name='note')),
                ('comparable', models.CharField(db_index=True, editable=False, max_length=20)),
                ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='autres_numeros', to='referentiels.contact')),
                ('lieu', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='autres_numeros', to='referentiels.lieu')),
            ],
            options={
                'verbose_name': 'autre numéro de téléphone',
                'verbose_name_plural': 'autres numéros de téléphone',
                'ordering': ['cree_le', 'pk'],
                'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('contact__isnull', False), ('lieu__isnull', True)), models.Q(('contact__isnull', True), ('lieu__isnull', False)), _connector='OR'), name='numero_d_une_seule_fiche'), models.UniqueConstraint(condition=models.Q(('archive_le__isnull', True), ('contact__isnull', False)), fields=('contact', 'comparable'), name='numero_actif_unique_par_contact'), models.UniqueConstraint(condition=models.Q(('archive_le__isnull', True), ('lieu__isnull', False)), fields=('lieu', 'comparable'), name='numero_actif_unique_par_lieu')],
            },
        ),
        migrations.RunPython(reprendre_second_telephone, migrations.RunPython.noop),
    ]
