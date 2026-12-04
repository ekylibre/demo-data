"""Fonctions de la recette des démos (bin/recette.py) qui ne parlent pas au réseau."""
import importlib.util
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("recette", Path(__file__).parents[1] / "bin" / "recette.py")
recette = importlib.util.module_from_spec(SPEC)
sys.modules["recette"] = recette
SPEC.loader.exec_module(recette)


def test_money_reads_lyvre_amounts():
    assert recette.money("12 280,80 €") == Decimal("12280.80")
    assert recette.money("-24 078,42 €") == Decimal("-24078.42")
    assert recette.money(None) == 0


def test_clock_matches_the_shared_cases():
    clock = recette.Clock(date(2025, 6, 1))
    assert clock.day("2024-02-29") == date(2023, 2, 28)
    assert clock.past("2026-05-31") and not clock.past("2026-06-02")


def test_report_marks_each_status():
    checks = [recette.Check("US-1", "a", "ok"), recette.Check("US-2", "b", "écart", "x"),
              recette.Check("US-3", "c", "échec")]
    text = recette.report(date(2026, 12, 3), checks)
    assert "✅ ok" in text and "⚠️ écart" in text and "❌ échec" in text and "03/12/2026" in text


def _rt(monkeypatch, env, status):
    """Contrôles « RT » de la recette, réseau simulé : les outils répondent 500, l'état admin vaut `status`."""
    import json

    monkeypatch.setattr(recette, "_post", lambda *a, **k: (500, b"{}"))
    monkeypatch.setattr(recette, "_get", lambda url, *a, **k: (200, json.dumps(status).encode())
                        if url.endswith("/admin/demo/status") else (404, b"{}"))
    checks = recette.run(date(2026, 12, 4), {"LYVRE_DEMO_SERVICE_KEY": "x", "FOURMY_DEMO_API_KEY": "x", **env})
    return {c.label: c for c in checks if c.story == "RT"}


def test_rt_sans_jeton_admin_non_verifie(monkeypatch):
    rt = _rt(monkeypatch, {}, {})
    assert rt and all(c.status == "non vérifié" for c in rt.values())


def test_rt_lit_l_etat_du_dernier_chargement(monkeypatch):
    import json

    counts = json.loads((Path(__file__).parents[1] / "fourmy" / "gaec-joulin.json").read_text("utf-8"))["meta"]["expected"]["counts"]
    status = {"state": "done", "result": {"counts": counts},
              "after": {"copernicus": None, "ignJob": "0123456789abcdef", "errors": []}}
    rt = _rt(monkeypatch, {"FOURMY_DEMO_ADMIN_TOKEN": "x"}, status)
    assert rt["Fourmy : photos de l'équipe"].status == "ok"
    assert rt["Fourmy : siège placé et préchargement IGN"].status == "ok"
    assert rt["Fourmy : intégration Copernicus"].status == "échec"
    assert any(c.status == "non vérifié" for c in rt.values())
