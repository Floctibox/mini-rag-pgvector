"""Mesure le recall@k de la recherche sur evaluation.json : python evaluer.py"""
import json
from pathlib import Path

from recherche import search


def recall(questions, k, chercher=search):
    compteur = 0
    for quest, pages in questions:
        for res in chercher(quest, k):
            if res["doc"] in pages:
                compteur += 1
                break
    return compteur / len(questions)


if __name__ == "__main__":
    donnees = json.loads(Path("evaluation.json").read_text(encoding="utf-8"))
    questions = [(d["question"], set(d["pages"])) for d in donnees]
    print(len(questions), "questions")
    for k in (1, 3, 5, 10):
        print(f"recall@{k} : {recall(questions, k):.0%}")
