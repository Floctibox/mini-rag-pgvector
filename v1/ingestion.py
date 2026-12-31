import requests
from base import CORPUS, PAGES, conn, model
from pathlib import Path
from pgvector import Vector

from bs4 import BeautifulSoup
def extraire_texte(html):
    texte = BeautifulSoup(html,"html.parser")
    extract = texte.find(id="docContent")
    for sup in extract.find_all(class_=["navheader","navfooter"]):
        sup.decompose()
    return extract.get_text()
def telecharger(page):
    chemin = CORPUS / f"{page}.html"
    Path("corpus").mkdir(exist_ok=True)
    if not chemin.exists():
        r = requests.get(f"https://www.postgresql.org/docs/18/{page}.html")
        r.raise_for_status()
        with open(chemin,"w",encoding="utf-8") as f:
            f.write(r.text)
    return chemin

def decouper(texte,taille=200,chevauchement=40):
    if chevauchement >= taille:
        raise ValueError("chevauchement trop grand")
    offsets= model.tokenizer(texte,add_special_tokens=False,return_offsets_mapping=True)["offset_mapping"]
    chunk = []
    pas = taille-chevauchement
    for i in range(0,len(offsets),pas):
        tranche = offsets[i:taille+i]
        debut = tranche[0][0]
        fin = tranche[-1][1]
        chunk.append(texte[debut:fin])
        if(taille+i >= len(offsets)):
            break
    return chunk

def ingerer(textes):
    total = 0
    with conn.transaction():
        for page,texte in textes.items(): 
            morceaux = decouper(texte)
            vecteurs = model.encode(morceaux)
            print(len(vecteurs),vecteurs.shape)
            conn.execute("DELETE FROM chunks WHERE doc=%s;",(page,))
            for i,(vect,text) in enumerate(zip(vecteurs,morceaux)):
                conn.execute("INSERT INTO chunks(doc,position,texte,embedding) VALUES(%s,%s,%s,%s);",(page,i,text,Vector(vect)))
            total = total + len(vecteurs)
    conn.commit()
    return total       

if __name__ == "__main__":
    texte = {}
    for pages in PAGES:
        chemin = telecharger(pages)
        html = chemin.read_text(encoding="utf-8")
        texte[pages] = extraire_texte(html)
    n = ingerer(texte)
    print(n,"chunk")