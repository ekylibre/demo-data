#!/usr/bin/env python3
"""Rechargement des trois démos (lot W5.1, appelé par .github/workflows/reload-demos.yml).

Ordre (conception §9.1) : Lyvre et Fourmy en parallèle, puis Aiffel, qui lit la ferme de Fourmy
(Aiffel n'est pas rechargé si Fourmy échoue). Chaque outil expose `POST …/reload {ref}` (202) et
`GET …/status` (`state` : idle, running, done, failed), derrière son jeton `Bearer`.

La nuit (`--mode night`), Lyvre n'est pas rechargé : son conteneur se remet à zéro lui-même chaque nuit
(`DEMO_RESET_AT`) et recharge la dernière version ; on vérifie seulement la version chargée, et on ne le
recharge que si elle n'est pas `--ref`.

Variables : `LYVRE_DEMO_ADMIN_TOKEN`, `FOURMY_DEMO_ADMIN_TOKEN`, `AIFFEL_DEMO_ADMIN_TOKEN` (obligatoires
pour les démos visées) ; `LYVRE_DEMO_URL`, `FOURMY_DEMO_URL`, `AIFFEL_DEMO_URL` (défaut : demo.<outil>.org).
Bibliothèque standard seulement. Code de sortie 1 si une démo échoue ; résumé Markdown dans
`GITHUB_STEP_SUMMARY` s'il est défini. Les jetons n'apparaissent jamais dans la sortie.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

TAG = re.compile(r"^[\w.-]{1,64}$")


@dataclass(frozen=True)
class Target:
    name: str
    url_env: str
    default_url: str
    path: str               # préfixe des routes d'administration de la démo
    token_env: str

    def version(self, status: dict) -> str | None:
        """Version du jeu chargée, selon la forme de l'état de chaque outil."""
        for holder in (status.get("loaded"), status.get("result")):
            if isinstance(holder, dict) and holder.get("version"):
                return str(holder["version"])
        return None


TARGETS = {
    "lyvre": Target("Lyvre", "LYVRE_DEMO_URL", "https://demo.lyvre.org", "/api/v1/demo", "LYVRE_DEMO_ADMIN_TOKEN"),
    "fourmy": Target("Fourmy", "FOURMY_DEMO_URL", "https://demo.fourmy.org", "/api/v1/admin/demo",
                     "FOURMY_DEMO_ADMIN_TOKEN"),
    "aiffel": Target("Aiffel", "AIFFEL_DEMO_URL", "https://demo.aiffel.org", "/demo", "AIFFEL_DEMO_ADMIN_TOKEN"),
}


class DemoError(Exception):
    pass


@dataclass
class Outcome:
    target: str
    ok: bool
    action: str             # rechargée, à jour, ignorée, échec
    version: str | None = None
    detail: str = ""
    seconds: float = 0.0
    log: list[str] = field(default_factory=list)


class Client:
    def __init__(self, target: Target, env: dict[str, str], timeout: float = 30.0):
        self.target = target
        base = (env.get(target.url_env) or target.default_url).rstrip("/")
        self.base = base + target.path
        token = (env.get(target.token_env) or "").strip()
        if not token:
            raise DemoError(f"{target.token_env} absent")
        self._auth = f"Bearer {token}"
        self.timeout = timeout

    def _call(self, method: str, route: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + route, data=data, method=method, headers={
            "Authorization": self._auth, "Accept": "application/json", "User-Agent": "demo-data-reload",
            **({"Content-Type": "application/json"} if data is not None else {}),
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                return resp.status, _json(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, _json(exc.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DemoError(f"{self.target.name} injoignable ({getattr(exc, 'reason', exc)})") from None

    def status(self) -> dict:
        code, body = self._call("GET", "/status")
        if code != 200:
            raise DemoError(f"GET status : HTTP {code}{_hint(code)}")
        return body

    def reload(self, ref: str) -> None:
        code, _ = self._call("POST", "/reload", {"ref": ref})
        if code == 409:
            return          # Lyvre : un chargement tourne déjà, on attend sa fin
        if code not in (200, 202):
            raise DemoError(f"POST reload : HTTP {code}{_hint(code)}")


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _hint(code: int) -> str:
    return {401: " (jeton refusé)", 404: " (démo absente ou jeton non configuré côté outil)"}.get(code, "")


def wait(client: Client, deadline: float, poll: float, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Attend la fin du chargement. Les trois outils passent l'état à « running » avant de répondre à
    `POST reload` : un « done » lu ensuite est bien celui de ce chargement."""
    while True:
        status = client.status()
        state = status.get("state")
        if state == "done":
            return status
        if state == "failed":
            raise DemoError(f"chargement en échec : {status.get('error') or 'sans message'}")
        if clock() >= deadline:
            raise DemoError(f"pas terminé après le délai (état {state!r})")
        sleep(poll)


def run_one(key: str, ref: str, mode: str, env: dict[str, str], wait_seconds: float, poll: float,
            sleep=time.sleep, clock=time.monotonic) -> Outcome:
    target = TARGETS[key]
    start = clock()
    try:
        client = Client(target, env)
        if key == "lyvre" and mode == "night":
            status = client.status()
            loaded = target.version(status)
            if status.get("state") != "failed" and (ref == "latest" or loaded == ref):
                return Outcome(target.name, True, "à jour", loaded, seconds=clock() - start)
        client.reload(ref)
        status = wait(client, clock() + wait_seconds, poll, sleep, clock)
        loaded = target.version(status)
        if ref != "latest" and loaded != ref:
            raise DemoError(f"version chargée {loaded!r} au lieu de {ref!r}")
        return Outcome(target.name, True, "rechargée", loaded, seconds=clock() - start)
    except DemoError as exc:
        return Outcome(target.name, False, "échec", detail=str(exc), seconds=clock() - start)


def run(ref: str, mode: str, only: list[str], env: dict[str, str], wait_seconds: float = 600, poll: float = 10,
        sleep=time.sleep, clock=time.monotonic) -> list[Outcome]:
    first = [k for k in ("lyvre", "fourmy") if k in only]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda k: run_one(k, ref, mode, env, wait_seconds, poll, sleep, clock), first))
    if "aiffel" in only:
        fourmy = next((o for o in outcomes if o.target == "Fourmy"), None)
        if fourmy is not None and not fourmy.ok:
            outcomes.append(Outcome("Aiffel", False, "ignorée", detail="Fourmy en échec : Aiffel non rechargé"))
        else:
            outcomes.append(run_one("aiffel", ref, mode, env, wait_seconds, poll, sleep, clock))
    return outcomes


def summary(ref: str, mode: str, outcomes: list[Outcome]) -> str:
    lines = [f"### Démos GAEC JOULIN : `{ref}` ({mode})", "", "| Démo | Résultat | Version | Durée | Détail |",
             "| --- | --- | --- | --- | --- |"]
    for o in outcomes:
        mark = "✅" if o.ok else "❌"
        lines.append(f"| {o.target} | {mark} {o.action} | {o.version or '—'} | {o.seconds:.0f} s | {o.detail} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="latest", help="étiquette de demo-data (défaut : latest)")
    parser.add_argument("--mode", choices=("night", "release", "manual"), default="manual")
    parser.add_argument("--only", default="lyvre,fourmy,aiffel", help="démos visées, séparées par des virgules")
    parser.add_argument("--wait", type=float, default=600, help="attente maximale par démo, en secondes")
    args = parser.parse_args(argv)
    if not TAG.match(args.ref):
        parser.error("étiquette invalide")
    only = [k.strip() for k in args.only.split(",") if k.strip()]
    if unknown := set(only) - set(TARGETS):
        parser.error(f"démos inconnues : {', '.join(sorted(unknown))}")

    outcomes = run(args.ref, args.mode, only, dict(os.environ), args.wait)
    text = summary(args.ref, args.mode, outcomes)
    print(text)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    failed = [o for o in outcomes if not o.ok]
    for o in failed:
        print(f"::error title=Démo {o.target}::{o.detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
