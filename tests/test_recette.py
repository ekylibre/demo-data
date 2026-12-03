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
