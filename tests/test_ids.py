from demodata.ids import Registry, slug, uid


def test_uid_is_stable():
    # Valeur figée : si elle change, tous les identifiants publiés changent (P-2).
    assert uid("GAEC-JOULIN") == "29832a23-fa8f-587b-b515-88f7ec54e898"


def test_slug():
    assert slug("Crédit qui bricole") == "CREDIT-QUI-BRICOLE"
    assert slug("Presse balle ronde") == "PRESSE-BALLE-RONDE"


def test_registry_refuses_type_clash():
    reg = Registry()
    reg.add("parcelle", "PARC-ZC01", "Petit champ")
    try:
        reg.add("article", "PARC-ZC01", "x")
    except ValueError:
        return
    raise AssertionError("un code ne peut pas changer de type")
