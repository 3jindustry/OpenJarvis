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
        ("Tu assures.", "Tu assures."),
        ("Unité 3 : 20,5 degrés.", "Unité 3 : 20,5 degrés."),
    ],
)
def test_everyday_words(written, said):
    assert in_quebec(written) == said
