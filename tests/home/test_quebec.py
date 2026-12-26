"""Everyday Québec words, without changing the meaning."""

import pytest

from openjarvis.home.quebec import in_quebec


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("Le week-end, il y a du monde.", "La fin de semaine, y a du monde."),
        ("Ce weekend, tu es libre ?", "Cette fin de semaine, t'es libre ?"),
        ("Bon week-end !", "Bonne fin de semaine !"),
        ("Il n'y a rien d'anormal.", "Y a rien d'anormal."),
        ("Je crois qu'il y a un groupe.", "Je crois qu'y a un groupe."),
        ("Ta voiture est dans la voiture ?", "Ton auto est dans l'auto ?"),
        ("Tu n'as pas froid ?", "T'as pas froid ?"),
        ("Un bon week-end du groupe.", "Une bonne fin de semaine du groupe."),
        ("Le groupe du week-end prochain", "Le groupe de la fin de semaine prochaine"),
        ("Ton beau week-end", "Ta belle fin de semaine"),
        ("Ce n'est plus froid.", "Ce n'est plus froid."),
        ("Il n'y a plus de chauffage.", "Il n'y a plus de chauffage."),
        ("Le bruit du coup de vent", "Le bruit du coup de vent"),
        ("Du coup, ça va.", "Faque, ça va."),
        ("S'il y a un problème", "S'il y a un problème"),
        ("Il y a plus de monde.", "Il y a plus de monde."),
        ("Tu as plus de temps.", "Tu as plus de temps."),
        ("Tous les week-ends", "Tous les week-ends"),
        ("Tu assures.", "Tu assures."),
        ("Unité 3 : 20,5 degrés.", "Unité 3 : 20,5 degrés."),
    ],
)
def test_everyday_words(written, said):
    assert in_quebec(written) == said
