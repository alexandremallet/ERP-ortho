# Décision D132 du 23/11/2026 (question 40, réponse « b ») : « Modèle payant pour tout ».
# - Le réglage par défaut de « Qui lit pour l'assistant » devient le modèle payant.
# - L'installation existante (la tablette, réglée sur « Modèle de la maison ») passe au
#   modèle payant. L'interrupteur général (assistant allumé ou éteint) n'est pas touché.
#   Tant qu'aucune clé n'est collée dans Plus → Assistant, rien ne part : les demandes
#   attendent.
# Retour en arrière : la ligne de réglages revient au modèle de la maison.

from django.db import migrations, models


def passer_au_payant(apps, schema_editor):
    ParametresIA = apps.get_model("assistant", "ParametresIA")
    ParametresIA.objects.update(fournisseur="payant")


def revenir_a_la_maison(apps, schema_editor):
    ParametresIA = apps.get_model("assistant", "ParametresIA")
    ParametresIA.objects.update(fournisseur="maison")


class Migration(migrations.Migration):

    dependencies = [
        ('assistant', '0007_cle_plages_aides'),
    ]

    operations = [
        migrations.AlterField(
            model_name='parametresia',
            name='fournisseur',
            field=models.CharField(choices=[('maison', 'Modèle de la maison'), ('payant', 'Modèle payant (Claude)'), ('maison_puis_payant', "Maison d'abord, payant si l'ordinateur de la maison ne répond plus")], default='payant', help_text="Modèle de la maison : rien ne sort du poste. Modèle payant : ce que l'assistant lit est envoyé à Anthropic.", max_length=20, verbose_name="Qui lit pour l'assistant"),
        ),
        migrations.RunPython(passer_au_payant, revenir_a_la_maison),
    ]
