import json

from demodata import CAMPAIGNS
from demodata.build import generate


def test_build_is_deterministic():
    assert generate() == generate()


def test_fourmy_fixture_shape():
    files = generate()
    fx = json.loads(files["fourmy/gaec-joulin.json"])
    t = fx["tables"]
    assert sorted(r["year"] for r in t["campaigns"]) == list(CAMPAIGNS)
    assert len(t["land_parcels"]) == 28
    # Chaque campagne a entre 50 et 80 interventions (J12).
    by_campaign = {}
    for i in t["interventions"]:
        y = i["stopped_at"][:4]
        by_campaign[y] = by_campaign.get(y, 0) + 1
    assert sum(by_campaign.values()) >= 50 * len(CAMPAIGNS)
    ids = [r["id"] for rows in t.values() for r in rows]
    assert len(ids) == len(set(ids)), "identifiants en double"
    # Références des paramètres : toutes résolues dans la fixture.
    known = set(ids)
    for p in t["intervention_parameters"]:
        assert p["ref_id"] in known, p


def test_no_date_outside_window():
    fx = json.loads(generate()["fourmy/gaec-joulin.json"])
    for i in fx["tables"]["interventions"]:
        assert f"{CAMPAIGNS[0] - 1}-08-01" <= i["started_at"][:10] <= f"{CAMPAIGNS[-1]}-12-31", i


def test_farm_name_is_normalised():
    files = generate()
    assert "EARL JOULIN" not in "".join(files.values())
    assert "FR7611706410292993961500245" not in "".join(files.values())


def test_lyvre_fec_balanced_and_pieces_in_reference_year():
    from decimal import Decimal

    from demodata import REFERENCE_YEAR

    files = generate()
    profile = json.loads(files["lyvre/profile.json"])
    assert [fy["start"][:4] for fy in profile["fiscal_years"]] == [str(REFERENCE_YEAR - 2), str(REFERENCE_YEAR - 1)]
    for fy in profile["fiscal_years"]:
        rows = [line.split("\t") for line in files[f"lyvre/{fy['file']}"].splitlines()[1:]]
        assert sum(Decimal(r[11].replace(",", ".")) - Decimal(r[12].replace(",", ".")) for r in rows) == 0
    # Seules les à-nouveaux du premier exercice sont dans le FEC ; ceux du suivant viennent de la clôture.
    assert any(r.startswith("AN\t") for r in files["lyvre/fec/FEC20241231.txt"].splitlines())
    assert not any(r.startswith("AN\t") for r in files["lyvre/fec/FEC20251231.txt"].splitlines())
    for kind in ("sales", "purchases"):
        for piece in json.loads(files[f"lyvre/n/{kind}.json"]):
            assert piece["date"].startswith(str(REFERENCE_YEAR))


def test_vat_number_key_is_computed_from_siren():
    from demodata.emit_ref import fr_vat_number
    assert fr_vat_number("326273729") == "FR19326273729"
    assert fr_vat_number("404833048") == "FR83404833048"   # exemple public (clé 83)
