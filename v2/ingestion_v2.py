from pgvector import Vector
from base import conn, model
from v2.corpus_v2 import blocs,pages_disponibles,telecharger
from v1.ingestion import decouper 

def nb_tokens(texte):
    return len(model.tokenizer(texte, add_special_tokens=False)["input_ids"])

def sections(blocs_page):
    res = []
    objet = []
    current_title = ""
    for title,content in blocs_page:
        if title == "titre":
            if objet:
                res.append({"titre":current_title, "blocs":objet})
            current_title = content
            objet = []
        else:
            objet.append((title,content))
    if objet:
        res.append({"titre":current_title, "blocs":objet})
    return res

def petits_morceaux(blocs_section,taille=100):
    res = []
    en_cours = []
    total_token = 0
    for genre, content in blocs_section:
        total = nb_tokens(content)
        if total > taille:
            if en_cours:
                res.append("\n".join(en_cours))
                en_cours = []
                total_token = 0
            if genre == "code":
                res.append(content)
            else:
                res.extend(decouper(content,taille,20))  
            continue
        if total+total_token > taille:
            res.append("\n".join(en_cours))
            en_cours=[]
            total_token = 0
        en_cours.append(content)
        total_token += total 
    if en_cours:
        res.append("\n".join(en_cours))
    return res

def ingerer_v2(pages):
    total = 0
    with conn.transaction():
        for n, (version, doc) in enumerate(pages, start=1):
            conn.execute("DELETE FROM sections_v2 WHERE version = %s AND doc = %s", (version, doc))

            for pos, sec in enumerate(sections(blocs(telecharger(version, doc)))):
                texte_section = "\n".join(texte for genre, texte in sec["blocs"])
                section_id = conn.execute(
                    """INSERT INTO sections_v2 (version, doc, position, titre, texte)
                       VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                    (version, doc, pos, sec["titre"], texte_section),
                ).fetchone()[0]
                
                morceaux = [f"{sec['titre']}\n{m}" for m in petits_morceaux(sec["blocs"])]
                vecteurs = model.encode(morceaux)
                for i, (morceau, vecteur) in enumerate(zip(morceaux, vecteurs)):
                    conn.execute(
                        """INSERT INTO morceaux_v2 (section_id, position, texte, embedding)
                           VALUES (%s, %s, %s, %s)""",
                        (section_id, i, morceau, Vector(vecteur)),
                    )
                total += len(morceaux)

            if n % 25 == 0:
                print(f"{n}/{len(pages)} pages", flush=True)
    conn.commit()
    return total

conn.execute("""CREATE TABLE IF NOT EXISTS sections_v2 (
    id bigserial PRIMARY KEY,
    version text NOT NULL,
    doc text NOT NULL,
    position integer NOT NULL,
    titre text NOT NULL,
    texte text NOT NULL,
    UNIQUE (version, doc, position))""")

conn.execute("""CREATE TABLE IF NOT EXISTS morceaux_v2 (
    id bigserial PRIMARY KEY,
    section_id bigint NOT NULL REFERENCES sections_v2 (id) ON DELETE CASCADE,
    position integer NOT NULL,
    texte text NOT NULL,
    embedding vector(384) NOT NULL,
    mots tsvector GENERATED ALWAYS AS (to_tsvector('english', texte)) STORED)""")
conn.commit()

if __name__ == "__main__":
    PAGES_V2 = pages_disponibles()
    print(len(PAGES_V2), "pages")
    print(ingerer_v2(PAGES_V2), "morceaux")