"""Agent d'optimisation SQL : python -m v2.agent "SELECT ..."

Il lit le plan, cherche dans la doc et teste sa correction sur la base jetable `demo` (python -m v2.base_demo).
"""
import json
import sys

import psycopg
from groq import BadRequestError, Groq

from v2.base_demo import connexion, nettoyer, schema
from llm_client import MODELE_GROQ
from v2.rag_v2 import sections_completes
from v2.recherche_v2 import hybride

demo = connexion()      # rôle limité, une transaction par commande
LECTURE = ("select", "with")


def parcourir(noeud):
    resultat = [noeud]
    for child in noeud.get("Plans",[]):
        resultat.extend(parcourir(child))
    return resultat

def expliquer(sql, essais=3):
    sql = nettoyer(sql,LECTURE)
    final = {}
    for i in range(essais):
        with demo.transaction(force_rollback=True):
            res = demo.execute("EXPLAIN (ANALYSE, FORMAT JSON)" + sql).fetchone()
            enveloppe = res[0][0]
            noeuds = parcourir(enveloppe["Plan"])
            temp = {
                "temps_ms":enveloppe["Execution Time"],
                "lignes":noeuds[0]["Actual Rows"],
                "lignes_filtrees":sum(n.get("Rows Removed by Filter",0) for n in noeuds),
                "noeuds":[n["Node Type"] for n in noeuds],
            }
        if not final:
            final = temp
        if final["temps_ms"] > temp["temps_ms"]:
            final = temp
    return final


def memes_lignes(sql_a, sql_b):
    sql_a = nettoyer(sql_a,LECTURE)
    sql_b = nettoyer(sql_b,LECTURE)
    res = demo.execute(f"({sql_a})EXCEPT ALL ({sql_b})").fetchall()
    res_2 = demo.execute(f"({sql_b}) EXCEPT ALL ({sql_a})").fetchall()
    if res == [] and res_2 == []:
        return True
    else:
        return False


def tester(sql, index=None, sql_reecrit=None):
    if index == None and sql_reecrit == None:
        raise ValueError("donne un index ou une requête réécrite")
    corriger = sql_reecrit or sql
    with demo.transaction(force_rollback=True):
        avant = expliquer(sql)
        if index:
            demo.execute(nettoyer(index, ("create index",)))
        apres = expliquer(corriger)
        pareil = memes_lignes(sql,corriger)
    return{
        "avant_ms":avant["temps_ms"],
        "apres_ms":apres["temps_ms"],
        "memes_lignes":pareil,
        "noeuds_apres":apres["noeuds"],
    }


def chercher_doc(question):
    extraits = sections_completes(hybride(question, 3), 800)      # petit plafond : tout l'historique repart à chaque tour
    return {"extraits": [f"({e['doc']}, {e['titre']}) {e['texte']}" for e in extraits]}

DECLARATIONS = [
    {"type": "function", "function": {
        "name": "expliquer",
        "description": "Run a SELECT query and summarize its real plan: time in ms, rows returned, rows removed by filters, node types. "
                       "Use it first, to find out why a query is slow. It changes nothing in the database.",
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "One SELECT query"},
            },
            "required": ["sql"],
        },
    }},
    {"type": "function", "function": {
        "name": "chercher_doc",
        "description": "Search the official PostgreSQL documentation and return the most relevant excerpts, each with its page name. "
                       "Use it to find or confirm the right technique before testing a fix.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "A short question in English about one technique, e.g. 'How do I index an expression?'"},
            },
            "required": ["question"],
        },
    }},
    {"type": "function", "function": {
        "name": "tester",
        "description": "Test a fix for a slow query, then undo it. Returns the time before and after in ms, whether both queries return the same rows, "
                       "and the new plan. Give index, sql_reecrit, or both. Always use it before proposing a fix.",
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "The original slow query, unchanged"},
                "index": {"type": "string", "description": "A full CREATE INDEX command, without CONCURRENTLY. Omit it if no index is needed."},
                "sql_reecrit": {"type": "string", "description": "The rewritten SELECT query, returning the same rows. Omit it if the query is unchanged."},
            },
            "required": ["sql"],
        },
    }},
]

OUTILS = { "expliquer":expliquer,"chercher_doc":chercher_doc,"tester":tester}


SYSTEM_AGENT = """You are a PostgreSQL performance expert. You receive one query and the database schema.
1. Always call expliquer on the query first.
2. If it is already fast (under 1 ms), change nothing.
3. Otherwise, look for the right technique with chercher_doc, then prove your fix with tester.
Never propose a fix you have not tested. The rewritten query must return the same rows.
Use one tool at a time. When you are done, the first line of your answer is exactly FIX or NO CHANGE,
then the SQL of the fix if there is one, then at most 3 sentences citing the documentation page used."""

USAGES = []      # tokens de chaque appel réussi : sert à calculer le coût dans le benchmark
client = Groq(max_retries=5)      # le SDK attend et réessaie tout seul après un 429

def appeler_groq(messages):
    for essai in range(3):
        try:
            r = client.chat.completions.create(model=MODELE_GROQ, messages=messages, tools=DECLARATIONS,
                                               temperature=0.2 * essai, max_completion_tokens=4096)
            break
        except BadRequestError:       # le modèle a écrit une demande d'outil invalide : on retente
            if essai == 2:
                raise
    USAGES.append(r.usage)
    m = r.choices[0].message
    message = {"role": "assistant", "content": m.content or ""}
    if m.tool_calls:
        message["tool_calls"] = [{"id": a.id, "type": "function",
                                  "function": {"name": a.function.name, "arguments": a.function.arguments}} for a in m.tool_calls]
    return message, r.usage.total_tokens


def executer_outil(nom, arguments):
    try:
        return OUTILS[nom](**json.loads(arguments))
    except (KeyError, TypeError, ValueError, psycopg.Error) as e:
        # KeyError : outil inconnu, TypeError : mauvais arguments,
        # ValueError : JSON invalide ou SQL refusé par nettoyer, psycopg.Error : erreur SQL
        return {"erreur": f"{type(e).__name__}: {e}"}


def agent(sql, max_tours=8, appeler=appeler_groq, system=SYSTEM_AGENT):
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Database schema:\n{schema(demo)}\n\nQuery:\n{sql}"},
    ]
    appels = []
    tokens = 0
    for tour in range(1, max_tours + 1):
        message, n = appeler(messages)
        tokens += n
        messages.append(message)                    # la demande du modèle, avant les résultats de ses outils
        demandes = message.get("tool_calls", [])
        if not demandes:                            # plus rien à exécuter : c'est la réponse finale
            return {"reponse": message["content"], "tours": tour, "tokens": tokens, "appels": appels}
        for d in demandes:
            nom, arguments = d["function"]["name"], d["function"]["arguments"]
            resultat = executer_outil(nom, arguments)
            appels.append({"nom": nom, "arguments": arguments, "resultat": resultat})
            messages.append({"role": "tool", "tool_call_id": d["id"], "content": json.dumps(resultat, ensure_ascii=False)})
    raise RuntimeError(f"pas de réponse après {max_tours} tours")


def prouve(appel):
    """Vrai si cet appel à `tester` montre un vrai gain, avec les mêmes lignes."""
    r = appel["resultat"]
    if appel["nom"] != "tester" or "erreur" in r:
        return False
    return r["memes_lignes"] and r["avant_ms"] >= 1 and r["apres_ms"] <= r["avant_ms"] / 2

def verdict(resultat):
    reponse = resultat["reponse"].strip().lstrip("*#` ")      # le modèle met parfois FIX en gras
    if reponse.startswith("NO CHANGE"):
        return "rien"
    if reponse.startswith("FIX") and any(prouve(a) for a in resultat["appels"]):
        return "corrigee"
    return "non prouvee"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('Usage : python -m v2.agent "SELECT ..."')
    r = agent(sys.argv[1])
    for a in r["appels"]:
        print("→", a["nom"], a["arguments"])
        print("   ", str(a["resultat"])[:250])
    print(f"\n{r['reponse']}\n\nVerdict du code : {verdict(r)} ({r['tours']} tours, {r['tokens']} tokens)")
