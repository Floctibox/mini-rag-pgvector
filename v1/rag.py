from llm_client import LLMClient, MODELE_GROQ
import re
import sys
from base import BASE_URL
from v1.recherche import search

REFUS = "The provided documentation does not answer this question."
SYSTEM = f"""You answer questions about PostgreSQL using only the numbered excerpts provided.

Rules:
1. Use only information written in the excerpts. Never use your own knowledge, even if you know the answer.
2. After each claim, cite the excerpt that supports it, in square brackets, like [1] or [1][3].
3. Only cite the excerpt numbers shown at the start of each excerpt, like [1]. Never cite section numbers such as [14.4.3].
4. If the excerpts do not contain the answer, write exactly this sentence and nothing else:
{REFUS}"""

def construire_prompt(question,chunks):
    lignes = []
    for pos,morceaux in enumerate(chunks,start=1):
        lignes.append(f"[{pos}] ({morceaux["doc"]})")
        lignes.append(f"{morceaux["texte"]}\n")
    lignes.append(f"Question: {question}")
    lignes.append("Cite the excerpt number after each claim, like [1].")
    prompt_final = "\n".join(lignes)
    return prompt_final

def citations(texte):
    number = []
    texte = texte.replace("【", "[").replace("】", "]")
    for groupe in re.findall(r"\[([\d, ]+)\]",texte):
        for morceaux in groupe.split(","):
            number.append(int(morceaux))
    number = set(number)
    number = sorted(number)
    return number


def repondre(question,client,k = 5):
    result_list = search(question,k)
    prompt = construire_prompt(question,result_list)
    result_dico = client.appeler(prompt,system=SYSTEM,temperature=0)
    number = citations(result_dico["texte"])
    sources = []
    invalides = []
    for nb in number:
        if 1 <= nb <= len(result_list):
            chunk = result_list[nb-1]
            sources.append({"numero": nb, "doc": chunk["doc"], "position": chunk["position"], "url": f"{BASE_URL}{chunk['doc']}.html"})
        else:
            invalides.append(nb)
    return {
        "question": question,
        "reponse": result_dico["texte"],
        "refus": REFUS in result_dico["texte"],
        "sources": sources,
        "citations_invalides": invalides,
        "tokens_in": result_dico["tokens_in"],
        "tokens_out": result_dico["tokens_out"],
        "latence_s": result_dico["latence_s"],
        "cout_usd": result_dico["cout_usd"],
    }


if __name__ == "__main__":
    client = LLMClient(MODELE_GROQ)
    resultat = repondre(sys.argv[1],client)
    print(resultat["reponse"], "\n")
    for s in resultat["sources"]:
        print(f"[{s['numero']}] {s['doc']} (chunk {s['position']}) {s['url']}")