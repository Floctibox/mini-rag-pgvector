"""Benchmark A / B / C / D sur donnees/benchmark_cas.json : python -m v2.benchmark

A : LLM seul. B : recherche sémantique. C : recherche hybride + sections entières. D : agent.
Le script reprend où il s'était arrêté, et s'arrête quand le quota Groq du jour est atteint.
"""
import json
import re
import time
from pathlib import Path
from statistics import mean, median

import psycopg
from groq import APIError, BadRequestError, RateLimitError

import v2.agent as module_agent
from llm_client import LLMClient, MODELE_GROQ, cout
from v2.agent import agent, appeler_groq, demo, prouve, tester
from v2.base_demo import schema
from v2.rag_v2 import construire_prompt_v2, nb_tokens, sections_completes
from v2.recherche_v2 import hybride, semantique

ARCHIS = "ABCD"
PLAFOND = 2000      # tokens d'extraits, le même pour B et C
FICHIER_CAS = Path("donnees/benchmark_cas.json")
FICHIER_QUESTIONS = Path("donnees/benchmark_questions.json")
FICHIER_RESULTATS = Path("donnees/benchmark_resultats.json")

FORMAT = """a single JSON object and nothing else:
{"decision": "FIX" or "NO CHANGE", "index": "CREATE INDEX ..." or null, "sql_reecrit": "SELECT ..." or null, "source": "page name" or null}
- index: at most one full CREATE INDEX command, without CONCURRENTLY.
- sql_reecrit: the full rewritten query. It must return the same rows, in the same order if there is an ORDER BY.
- source: only the page name of the documentation excerpt you relied on, such as "sql-analyze", without version or title. null if you did not use one.
- If the query does not need to change, or cannot be made at least twice as fast, answer NO CHANGE with null everywhere else."""

SYSTEM_ABC = f"""You are a PostgreSQL 19 performance expert. You receive a database schema and one query.
Decide whether the query needs a fix: one index, one rewritten query, or both.
If documentation excerpts are provided, use them only when they are relevant.
Answer with {FORMAT}"""

SYSTEM_D = f"""You are a PostgreSQL 19 performance expert. You receive a database schema and one query.
1. Always call expliquer on the query first.
2. If it is already fast (under 1 ms), change nothing.
3. Otherwise, look for the right technique with chercher_doc, then prove your fix with tester.
Never propose a fix you have not tested. Use one tool at a time.
When you are done, answer with {FORMAT}"""

SYSTEM_QUESTION = """You prepare a search in the PostgreSQL documentation.
You receive a database schema and one query. Write one short question in English about the PostgreSQL feature
that matters most for the performance of this query. Do not use table or column names, and do not answer the question."""


def enonce(cas):
    return f"Database schema:\n{schema(demo)}\n\nQuery:\n{cas['sql']}"


# --- Lire et juger une réponse ---

def extraire(reponse):
    """Le JSON de la réponse, toujours avec les quatre clés. None s'il est absent, cassé, ou sans décision valable."""
    if not reponse:
        return None
    a, b = reponse.find("{"), reponse.rfind("}")
    if a == -1 or b == -1:
        return None
    try:
        brut = json.loads(reponse[a:b + 1])
    except ValueError:
        return None
    if brut.get("decision") not in ("FIX", "NO CHANGE"):
        return None
    return {cle: brut.get(cle) or None for cle in ("decision", "index", "sql_reecrit", "source")}


def meme_ordre(sql_a, sql_b):
    return demo.execute(sql_a).fetchall() == demo.execute(sql_b).fetchall()


def juger(correction, cas):
    if not correction:
        return "illisible"
    if correction["decision"] == "NO CHANGE":
        return "rien"
    reecrit = correction["sql_reecrit"]
    try:
        r = tester(cas["sql"], correction["index"], reecrit)
        if not r["memes_lignes"]:
            return "lignes differentes"
        if cas["ordre"] and reecrit and not meme_ordre(cas["sql"], reecrit):
            return "lignes differentes"
    except (psycopg.Error, ValueError, AttributeError):      # AttributeError : une liste ou un objet au lieu d'un texte SQL
        return "erreur sql"
    return "corrigee" if prouve({"nom": "tester", "resultat": r}) else "gain insuffisant"


def source_recue(correction, docs):
    """None si aucune source n'est citée. Sinon : le nom d'une page reçue apparaît-il dans la source ?"""
    if not correction or not correction["source"]:
        return None
    mots = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(correction["source"])))
    return bool(mots & set(docs))


# --- Poser un cas à une architecture ---

def question_doc(cas, client):
    """La question cherchée dans la doc, écrite une fois par cas, puis la même pour B et C."""
    questions = json.loads(FICHIER_QUESTIONS.read_text(encoding="utf-8")) if FICHIER_QUESTIONS.exists() else {}
    if cas["id"] not in questions:
        r = client.appeler(enonce(cas), system=SYSTEM_QUESTION, temperature=0)
        if not r["texte"]:
            raise RuntimeError("pas de question de recherche")
        questions[cas["id"]] = {cle: r[cle] for cle in ("texte", "tokens_in", "tokens_out", "latence_s", "cout_usd")}
        FICHIER_QUESTIONS.write_text(json.dumps(questions, ensure_ascii=False, indent=2), encoding="utf-8")
    return questions[cas["id"]]


def plafonner(morceaux, plafond=PLAFOND):
    """Les premiers morceaux, tant que leur total tient dans le plafond."""
    gardes = []
    for m in morceaux:
        plafond -= nb_tokens(m["texte"])
        if plafond < 0:
            break
        gardes.append(m)
    return gardes


def mesurer_agent(cas, appeler):
    module_agent.USAGES.clear()             # l'agent y range l'usage de chaque appel à Groq
    debut = time.perf_counter()
    r = agent(cas["sql"], appeler=appeler, system=SYSTEM_D)
    latence = time.perf_counter() - debut
    docs = []
    for a in r["appels"]:
        if a["nom"] == "chercher_doc":      # chaque extrait commence par « (page, titre) »
            docs += [re.match(r"\(([^,]+),", e).group(1) for e in a["resultat"].get("extraits", [])]
    entree = sum(u.prompt_tokens for u in module_agent.USAGES)
    sortie = sum(u.completion_tokens for u in module_agent.USAGES)
    return {"texte": r["reponse"], "tokens_in": entree, "tokens_out": sortie, "latence_s": latence,
            "cout_usd": cout(MODELE_GROQ, entree, sortie), "docs": docs, "requetes": r["tours"],
            "appels": [{"nom": a["nom"], "arguments": a["arguments"]} for a in r["appels"]]}


def demander(cas, archi, client, appeler=appeler_groq):
    if archi not in ARCHIS:
        raise ValueError(archi)
    if archi == "D":
        r = mesurer_agent(cas, appeler)
    else:
        q, extraits = None, []
        if archi in "BC":
            q = question_doc(cas, client)
            if archi == "B":
                extraits = plafonner(semantique(q["texte"], 20))
            else:
                extraits = sections_completes(hybride(q["texte"], 5), PLAFOND)
        r = client.appeler(construire_prompt_v2(enonce(cas), extraits), system=SYSTEM_ABC, temperature=0)
        r["docs"], r["requetes"] = [e["doc"] for e in extraits], 1
        if q:                               # la question fait partie du coût de B et de C
            r["requetes"] = 2
            for cle in ("tokens_in", "tokens_out", "latence_s", "cout_usd"):
                r[cle] += q[cle]
    correction = extraire(r["texte"])
    resultat = {"id": cas["id"], "archi": archi, "reponse": r["texte"], "correction": correction, "docs": r["docs"],
                "source_recue": source_recue(correction, r["docs"]), "requetes": r["requetes"],
                "tokens_in": r["tokens_in"], "tokens_out": r["tokens_out"], "latence_s": r["latence_s"], "cout_usd": r["cout_usd"]}
    if "appels" in r:
        resultat["appels"] = r["appels"]
    return resultat


# --- La série ---

def lancer(liste_cas, fichier, poser, pause=time.sleep):
    resultats = json.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else []
    faits = {(r["id"], r["archi"]) for r in resultats}
    for cas in liste_cas:
        for archi in ARCHIS:
            if (cas["id"], archi) in faits:
                continue
            try:
                r = poser(cas, archi)
                r["verdict"] = juger(r["correction"], cas)
            except APIError as e:
                # 400 : demande d'outil invalide, 413 : conversation trop longue. C'est le modèle qui échoue.
                # Le reste (quota, réseau) n'est pas sa faute : on n'enregistre rien, on refera cet appel.
                if not isinstance(e, BadRequestError) and getattr(e, "status_code", None) != 413:
                    print("Quota Groq atteint, relance demain." if isinstance(e, RateLimitError) else "Arrêt, relance plus tard.", e)
                    return resultats
                r = {"id": cas["id"], "archi": archi, "verdict": "echec"}
            except RuntimeError:
                r = {"id": cas["id"], "archi": archi, "verdict": "echec"}
            resultats.append(r)
            fichier.write_text(json.dumps(resultats, ensure_ascii=False, indent=2), encoding="utf-8")
            print(cas["id"], archi, r["verdict"], flush=True)
            pause(max(7, 60 * (r.get("tokens_in", 0) + r.get("tokens_out", 0)) / 8000))      # 8 000 tokens/min
    return resultats


def tableau(resultats, liste_cas):
    """Compare seulement les cas faits par les quatre architectures."""
    par_id = {c["id"]: c for c in liste_cas}
    complets = [c for c in liste_cas if sum(r["id"] == c["id"] for r in resultats) == len(ARCHIS)]
    ids = {c["id"] for c in complets}
    if not ids:
        print("Aucun cas complet pour l'instant.")
        return
    groupe = {x: [r for r in resultats if r["archi"] == x and r["id"] in ids] for x in ARCHIS}

    def reussi(r):
        return r["verdict"] == par_id[r["id"]]["attendu"]

    def ligne(nom, f):
        print(f"{nom:<24}" + "".join(f"{f(groupe[x]):>12}" for x in ARCHIS))

    def calcul(cle, forme, f=mean):
        def g(lignes):
            valeurs = [r[cle] for r in lignes if cle in r]      # un échec n'a pas de mesures
            return format(f(valeurs), forme) if valeurs else "-"
        return g

    print(f"\n{len(ids)} cas complets sur {len(liste_cas)}\n{'':<24}" + "".join(f"{x:>12}" for x in ARCHIS))
    ligne("réussis", lambda g: sum(reussi(r) for r in g))
    for famille in ("classique", "difficile", "rien", "nouveaute"):
        n = sum(c["famille"] == famille for c in complets)
        ligne(f"  {famille} / {n}", lambda g: sum(reussi(r) for r in g if par_id[r["id"]]["famille"] == famille))
    for verdict in ("illisible", "echec", "erreur sql", "lignes differentes"):
        ligne(verdict, lambda g: sum(r["verdict"] == verdict for r in g))
    ligne("sources non reçues", lambda g: sum(r.get("source_recue") is False for r in g))
    ligne("requêtes Groq", calcul("requetes", "d", sum))
    ligne("tokens entrée, moyenne", calcul("tokens_in", ".0f"))
    ligne("tokens sortie, moyenne", calcul("tokens_out", ".0f"))
    ligne("latence médiane (s)", calcul("latence_s", ".2f", median))
    ligne("coût total ($)", calcul("cout_usd", ".4f", sum))


if __name__ == "__main__":
    cas_du_jeu = json.loads(FICHIER_CAS.read_text(encoding="utf-8"))
    client = LLMClient(MODELE_GROQ)
    tableau(lancer(cas_du_jeu, FICHIER_RESULTATS, lambda cas, archi: demander(cas, archi, client)), cas_du_jeu)
