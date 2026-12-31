import sys

from base import conn, model
from v2.corpus_v2 import URL
from llm_client import LLMClient, MODELE_GROQ
from v2.recherche_v2 import hybride
from sentence_transformers import CrossEncoder


reranker_modele = CrossEncoder("cross-encoder/ms-marco-MiniLM-L6-v2")

SYSTEM_DUEL = """You answer questions about PostgreSQL 19.
Answer in at most 6 sentences. Give the exact names of the commands, options, parameters and default values.
If numbered documentation excerpts are provided, rely on them first and cite them like [1]."""

def nb_tokens(texte):
    return len(model.tokenizer(texte, add_special_tokens=False)["input_ids"])

def reranker(question,resultats,k=5):
    rank = []
    result = []
    for res in resultats:
        rank.append((question,res["texte"]))
    res = reranker_modele.predict(rank)
    ordre = res.argsort()
    ordre = ordre[::-1]
    for i in ordre[:k]:
        result.append(resultats[i])
    return result

def sections_completes(resultats, plafond=2000):
    sortie = []
    prises = set()      # sections déjà envoyées en entier
    reste = plafond     # tokens encore disponibles
    for r in resultats:
        if r["section_id"] in prises:
            continue
        texte = conn.execute("SELECT texte FROM sections_v2 WHERE id = %s", (r["section_id"],)).fetchone()[0]
        if nb_tokens(texte) <= reste:
            prises.add(r["section_id"])
        else:
            texte = r["texte"]              # trop grande : on se rabat sur le petit morceau
            if nb_tokens(texte) > reste:
                continue
        reste -= nb_tokens(texte)
        sortie.append({"version": r["version"], "doc": r["doc"], "titre": r["titre"], "texte": texte})
    return sortie

def avancee(question,k=5,candidats=20):
    resultat = hybride(question,candidats,candidats)
    return reranker(question,resultat,k)

def construire_prompt_v2(question, extraits):
    lignes = []
    for i, e in enumerate(extraits, start=1):
        lignes.append(f"[{i}] (PostgreSQL {e['version']}, {e['doc']}, {e['titre']})\n{e['texte']}\n")
    lignes.append(f"Question: {question}")
    return "\n".join(lignes)

def demander(cas, archi, client):
    # la seule différence entre les deux : des extraits, ou aucun
    extraits = sections_completes(avancee(cas["question"])) if archi == "v2" else []
    r = client.appeler(construire_prompt_v2(cas["question"], extraits), system=SYSTEM_DUEL, temperature=0)
    return {
        "id": cas["id"],
        "archi": archi,
        "reponse": r["texte"],
        "tokens_in": r["tokens_in"],
        "tokens_out": r["tokens_out"],
        "latence_s": r["latence_s"],
        "cout_usd": r["cout_usd"],
        "docs": [e["doc"] for e in extraits],
    }


if __name__ == "__main__":
    question = sys.argv[1]
    client = LLMClient(MODELE_GROQ)
    extraits = sections_completes(hybride(question, 5))
    prompt = construire_prompt_v2(question, extraits)
    r = client.appeler(prompt, system=SYSTEM_DUEL, temperature=0)
    print(r["texte"], "\n")
    for i, e in enumerate(extraits, start=1):
        print(f"[{i}] PostgreSQL {e['version']}, {e['titre']} : {URL.format(version=e['version'], page=e['doc'])}")
