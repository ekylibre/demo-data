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


def test_lyvre_fec_n2_then_entered_years():
    """Format 2 (M-6) : un FEC pour N-2, puis N-1 et N saisis, chacun dans son exercice, résultats distincts."""
    from datetime import date
    from decimal import Decimal

    from demodata import REFERENCE_YEAR

    files = generate()
    profile = json.loads(files["lyvre/profile.json"])
    assert [fy["start"][:4] for fy in profile["fiscal_years"]] == [str(REFERENCE_YEAR - 2)]
    assert [y["dir"] for y in profile["entered_years"]] == ["n1"] and profile["current_year"]["dir"] == "n"
    rows = [line.split("\t") for line in files["lyvre/fec/FEC20241231.txt"].splitlines()[1:]]
    assert sum(Decimal(r[11].replace(",", ".")) - Decimal(r[12].replace(",", ".")) for r in rows) == 0
    assert any(r[0] == "AN" for r in rows)
    assert "lyvre/fec/FEC20251231.txt" not in files
    totals = {}
    for folder, year in (("n1", REFERENCE_YEAR - 1), ("n", REFERENCE_YEAR)):
        for kind in ("sales", "purchases"):
            for piece in json.loads(files[f"lyvre/{folder}/{kind}.json"]):
                assert piece["date"].startswith(str(year))
        totals[folder] = json.loads(files["lyvre/expected.json"])[f"{folder}_totals"]["sales_untaxed"]
    assert totals["n1"] != totals["n"]
    # Le 5 janvier, l'exercice qui s'ouvre a déjà des pièces.
    early = [p for p in json.loads(files["lyvre/n/purchases.json"]) if p["date"] <= f"{REFERENCE_YEAR}-01-05"]
    assert len(early) >= 2 and all(date.fromisoformat(p["date"]).year == REFERENCE_YEAR for p in early)
    # Le registre des immobilisations est repris en N-1 ; N ne porte que ses acquisitions.
    assert len(json.loads(files["lyvre/n1/assets.json"])) > len(json.loads(files["lyvre/n/assets.json"])) >= 1


def test_vat_number_key_is_computed_from_siren():
    from demodata.emit_ref import fr_vat_number
    assert fr_vat_number("326273729") == "FR19326273729"
    assert fr_vat_number("404833048") == "FR83404833048"   # exemple public (clé 83)


def test_fourmy_retours_de_test():
    """Retours de test de demo.fourmy.org (04/12/2026) : siège, sols, références, photos, avatars, TVA."""
    import hashlib
    from collections import Counter

    import yaml

    files = generate()
    fx = json.loads(files["fourmy/gaec-joulin.json"])
    t, up, meta = fx["tables"], fx["upserts"], fx["meta"]
    # TVA : clé calculée, la même que ref/farm.yml.
    assert t["farms"][0]["vat_number"] == yaml.safe_load(files["ref/farm.yml"])["vat_number"] == "FR19326273729"
    # Production de référence Lexicon de chaque activité (IFT).
    refs = {a["cap_code"]: a["reference"] for a in t["activities"]}
    assert refs["MIS"] == "silage_corn" and refs["BTH"] == "winter_common_wheat" and None not in refs.values()
    # Siège : complété sur sa clé (le déclencheur de Fourmy le crée avec la ferme), position fixe.
    assert meta["upserts"]["farm_sites"]["key"] == ["farm_id", "is_headquarters"]
    (hq,) = up["farm_sites"]
    assert hq["is_headquarters"] and hq["postal_code"] == "17250" and hq["insee_code"] == "17387"
    assert hq["location"].startswith("SRID=4326;POINT(-0.78")
    # Sols : une fiche par parcelle, par code de zone ; silty_clay_soil → argilo_calcaire.
    soils = up["parcel_soils"]
    assert {s["land_parcel_id"] for s in soils} == {p["id"] for p in t["land_parcels"]}
    assert Counter(s["soil_type"] for s in soils) == {"argilo_calcaire": 18, "argileux_sablo_argileux": 8, "limoneux": 2}
    assert all("id" not in s for s in soils)
    # Photos avant les personnes, octets bytea en hexadécimal, sans EXIF.
    assert list(t).index("person_photos") < list(t).index("people")
    photos = {p["id"]: p for p in t["person_photos"]}
    with_photo = {p["first_name"] for p in t["people"] if p["photo_id"]}
    assert with_photo == {"Christian", "David", "Antoine"}
    for p in photos.values():
        data = bytes.fromhex(p["bytes"][2:])
        assert p["bytes"].startswith("\\x") and data[:2] == b"\xff\xd8" and b"Exif\x00\x00" not in data
        assert hashlib.sha256(data).hexdigest() == p["sha256"] and len(data) == p["size"]
    # Avatars des trois tracteurs CASE-IH.
    avatars = {e["name"]: e["avatar"] for e in t["equipments"] if e["avatar"]}
    assert set(avatars) == {"Tracteur CASE-IH 533", "Tracteur CASE-IH 745", "Tracteur CASE-IH 745 Desilleuse fourche"}
    assert all(a["template"] == "tractor" and a["colors"]["body"] == "#C8302A" for a in avatars.values())


def test_associates_single_source():
    """J-3 : mêmes associés partout (ref/farm.yml, profil Lyvre, personnes de Fourmy et d'Aiffel)."""
    import yaml

    files = generate()
    ref = yaml.safe_load(files["ref/farm.yml"])
    names = {f"{a['first_name']} {a['last_name']}" for a in ref["associates"]}
    assert names == {"Christian JOULIN", "Laurent JOULIN", "Dominique JOULIN"}
    assert json.loads(files["lyvre/profile.json"])["associates"] == 3
    people = {p["name"] for p in json.loads(files["fourmy/gaec-joulin.json"])["tables"]["people"]}
    assert names <= people
    memory = yaml.safe_load(files["aiffel/farm.yml"])
    roles = {m["text"]: m["note"] for m in memory["memory"] if m["ref"].startswith("PERS-")}
    assert {n for n, r in roles.items() if r in ("associate", "manager")} == names
