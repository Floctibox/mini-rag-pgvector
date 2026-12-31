from base import conn, model
from pgvector import Vector

def search(question,k = 5):
    if k < 1:
        raise ValueError("")
    res=[]
    v = Vector(model.encode(question))
    docs = conn.execute("SELECT doc,position,texte,embedding <=> %s as distance FROM chunks ORDER BY distance LIMIT %s",(v,k)).fetchall()
    for doc,position,texte,distance in docs:
        res.append({"doc":doc,"position":position,"texte":texte,"distance":distance})
    return res