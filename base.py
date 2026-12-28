"""Fourni : le modèle d'embedding et la connexion, partagés par tous les fichiers du projet."""
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

load_dotenv()
CORPUS = Path("corpus")
BASE_URL = "https://www.postgresql.org/docs/18/"
PAGES = [
    # chapitre 11 : index
    "indexes-intro", "indexes-types", "indexes-multicolumn", "indexes-ordering",
    "indexes-bitmap-scans", "indexes-unique", "indexes-expressional", "indexes-partial",
    "indexes-index-only-scans", "indexes-opclass", "indexes-collations", "indexes-examine",
    # chapitre 14 : performance
    "using-explain", "planner-stats", "explicit-joins", "populate",
    # commandes et maintenance
    "sql-explain", "sql-createindex", "sql-analyze", "routine-vacuuming",
]

model = SentenceTransformer("all-MiniLM-L6-v2")
conn = psycopg.connect(
    host="127.0.0.1", port=5433, dbname="rag", user="rag",
    password=os.environ["POSTGRES_PASSWORD"],
)
conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
conn.commit()
register_vector(conn)
conn.execute("""CREATE TABLE IF NOT EXISTS chunks (
    id bigserial PRIMARY KEY, doc text NOT NULL, position integer NOT NULL,
    texte text NOT NULL, embedding vector(384) NOT NULL,
    CONSTRAINT chunk_meme_page UNIQUE (position, doc))""")
conn.commit()
