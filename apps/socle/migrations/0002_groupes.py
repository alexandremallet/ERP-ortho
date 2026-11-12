"""Groupes des deux rôles du brief §3 : Orthophoniste et Gestionnaire."""
from django.db import migrations

ROLES = ("Orthophoniste", "Gestionnaire")


def creer_groupes(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for nom in ROLES:
        Group.objects.get_or_create(name=nom)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("socle", "0001_initial"),
    ]

    # Retour arrière sans effet : un groupe ne se supprime pas (brief §3, « on archive »).
    operations = [migrations.RunPython(creer_groupes, migrations.RunPython.noop)]
