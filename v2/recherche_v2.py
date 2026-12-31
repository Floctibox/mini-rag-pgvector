"""Recherche v2 : sémantique, lexicale, et leur fusion (RRF), sur les morceaux de la doc PostgreSQL 17 à 19."""
from pgvector import Vector

from base import conn, model

CHAMPS = ("id", "section_id", "version", "doc", "titre", "texte")

def en_dicts(lignes):
    return [dict(zip(CHAMPS, ligne)) for ligne in lignes]

def semantique(question, k=20):
    v = Vector(model.encode(question))
    return en_dicts(conn.execute(
        """SELECT m.id, s.id, s.version, s.doc, s.titre, m.texte
           FROM morceaux_v2 m JOIN sections_v2 s ON s.id = m.section_id
           ORDER BY m.embedding <=> %s
           LIMIT %s""", (v, k)).fetchall())


def lexicale(question, k=20):
    return en_dicts(conn.execute(
        """WITH r AS (
               SELECT replace(plainto_tsquery('english', %s)::text, ' & ', ' | ')::tsquery AS requete
           )
           SELECT m.id, s.id, s.version, s.doc, s.titre, m.texte
           FROM r, morceaux_v2 m JOIN sections_v2 s ON s.id = m.section_id
           WHERE m.mots @@ r.requete
           ORDER BY ts_rank(m.mots, r.requete) DESC, m.id
           LIMIT %s""", (question, k)).fetchall())


def fusion(listes, k=5, c=60):
    scores = {}
    par_id = {}
    for liste in listes:
        for rang, resultat in enumerate(liste, start=1):
            i = resultat["id"]
            scores[i] = scores.get(i, 0) + 1 / (c + rang)
            par_id[i] = resultat
    meilleurs = sorted(scores, key=scores.get, reverse=True)[:k]
    return [par_id[i] for i in meilleurs]

def hybride(question, k=5, n=20):
    return fusion([semantique(question, n), lexicale(question, n)], k)
