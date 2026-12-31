"""Télécharge la doc PostgreSQL 17 à 19 et transforme une page HTML en blocs ordonnés.

Lancer une fois : python -m v2.corpus_v2   (reprend où il s'est arrêté si on le relance)
"""
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

DOSSIER = Path("corpus") / "v2"
URL = "https://www.postgresql.org/docs/{version}/{page}.html"

# Doc 19 : ces chapitres et toutes leurs sous-pages (lues dans leur sommaire)
CHAPITRES = [
    "ddl", "dml", "queries", "indexes", "textsearch", "mvcc", "performance-tips", "parallel-query",
    "runtime-config", "maintenance", "monitoring", "wal", "jit", "sql-commands",
]
# Modules utiles pour l'optimisation
MODULES = ["pgplanadvice", "pgstashadvice", "pgstatstatements", "pgbuffercache", "pgstattuple",
           "auto-explain", "btree-gin", "btree-gist", "pgtrgm"]
# Notes de version : chacune est dans la doc de sa version
NOTES = [("17", "release-17"), ("18", "release-18"), ("19", "release-19")]


def fichier(version, page):
    return DOSSIER / version / f"{page}.html"


def telecharger(version, page):
    """Renvoie le HTML de la page. Ne la redemande pas au site si elle est déjà sur le disque."""
    chemin = fichier(version, page)
    if not chemin.exists():
        r = requests.get(URL.format(version=version, page=page), timeout=30)
        r.raise_for_status()
        chemin.parent.mkdir(parents=True, exist_ok=True)
        provisoire = chemin.with_suffix(".tmp")
        provisoire.write_text(r.text, encoding="utf-8")
        provisoire.replace(chemin)
        time.sleep(0.5)  # on ne surcharge pas le site
    return chemin.read_text(encoding="utf-8")


def sous_pages(html):
    contenu = BeautifulSoup(html, "html.parser").find(id="docContent")
    pages = []
    for lien in contenu.select(".toc a[href]"):
        page = lien["href"].split("#")[0]
        if re.fullmatch(r"[a-z0-9-]+\.html", page) and page[:-5] not in pages:
            pages.append(page[:-5])
    return pages


def telecharger_tout():
    a_faire = list(NOTES)
    for chapitre in CHAPITRES:
        a_faire.append(("19", chapitre))
        a_faire += [("19", page) for page in sous_pages(telecharger("19", chapitre))]
    a_faire += [("19", page) for page in MODULES]
    a_faire = list(dict.fromkeys(a_faire))
    ratees = []
    for i, (version, page) in enumerate(a_faire, start=1):
        try:
            telecharger(version, page)
        except requests.RequestException as e:
            ratees.append(f"{version}/{page} ({e})")
        if i % 25 == 0:
            print(f"{i}/{len(a_faire)} pages", flush=True)
    print(len(a_faire) - len(ratees), "pages sur le disque,", len(ratees), "ratée(s)")
    for ligne in ratees:
        print(" -", ligne)


def pages_disponibles():
    """[(version, page), ...] : toutes les pages déjà sur le disque."""
    return sorted((c.parent.name, c.stem) for c in DOSSIER.glob("*/*.html"))


TITRES = {"h1", "h2", "h3", "h4", "h5"}
FEUILLES = {"p", "dt", "tr"}
ENCADRES = {"note", "tip", "warning", "caution", "important"}


def _propre(texte):
    return re.sub(r"\s+", " ", texte).strip()


def blocs(html):
    """La page dans l'ordre de lecture : [(genre, texte), ...] avec genre = "titre", "texte" ou "code"."""
    contenu = BeautifulSoup(html, "html.parser").find(id="docContent")
    for inutile in contenu.select(".navheader, .navfooter, .toc, .id_link, .indexterm"):
        inutile.decompose()
    resultat = []

    def ajouter(genre, texte):
        if texte:
            resultat.append((genre, texte))

    def visiter(noeud):
        for enfant in noeud.children:
            if isinstance(enfant, NavigableString):
                if type(enfant) is NavigableString:
                    ajouter("texte", _propre(enfant))
            elif isinstance(enfant, Tag):
                if enfant.name in TITRES:
                    texte = _propre(enfant.get_text())
                    ajouter("texte" if texte.lower() in ENCADRES else "titre", texte)
                elif enfant.name == "pre":
                    ajouter("code", enfant.get_text().strip("\n"))
                elif enfant.find(["pre", "p", "dt", "tr", "li", "div", *TITRES]) and enfant.name != "tr":
                    visiter(enfant)
                elif enfant.name == "tr":
                    cases = [_propre(c.get_text(" ")) for c in enfant.find_all(["td", "th"], recursive=False)]
                    ajouter("texte", " | ".join(c for c in cases if c))
                else:
                    ajouter("texte", _propre(enfant.get_text()))

    visiter(contenu)
    return resultat


if __name__ == "__main__":
    telecharger_tout()
