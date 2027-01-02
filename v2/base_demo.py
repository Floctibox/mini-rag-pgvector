"""Base jetable pour l'agent : python -m v2.base_demo la crée (ou la refait à neuf).

Elle tourne en PostgreSQL 19, dans son propre conteneur (service `demo`), séparé de la base `rag`.
L'agent se connecte avec le rôle `agent`, qui n'est pas superutilisateur.
"""
import os

import psycopg
from dotenv import load_dotenv
from psycopg import sql

load_dotenv()
HOTE = {"host": "127.0.0.1", "port": int(os.environ.get("DEMO_PORT", 5434))}

TABLES = """
CREATE TABLE users (id integer PRIMARY KEY, email text NOT NULL, name text NOT NULL);
INSERT INTO users SELECT i, 'User' || i || '@Example.com', 'Name ' || i FROM generate_series(1, 300000) i;
CREATE INDEX users_email ON users (email);

CREATE TABLE orders (id integer PRIMARY KEY, customer_id integer NOT NULL, created_at timestamp NOT NULL, total numeric(10,2) NOT NULL);
INSERT INTO orders
SELECT i, 1 + (i::bigint * 7919) % 50000, timestamp '2026-01-01' + i * interval '25 seconds', (i % 50000) / 100.0
FROM generate_series(1, 1000000) i;
CREATE INDEX orders_created_at ON orders (created_at);

CREATE TABLE jobs (id integer PRIMARY KEY, status text NOT NULL, payload text NOT NULL);
INSERT INTO jobs SELECT i, CASE WHEN i > 499500 THEN 'pending' ELSE 'done' END, 'payload ' || i FROM generate_series(1, 500000) i;

CREATE TABLE countries (code text PRIMARY KEY, name text NOT NULL);
INSERT INTO countries SELECT 'C' || i, 'Country ' || i FROM generate_series(1, 100) i;

CREATE TABLE customers (id integer PRIMARY KEY, name text NOT NULL, country text NOT NULL, referred_by integer);
INSERT INTO customers
SELECT i, 'Customer ' || i, CASE WHEN i % 5000 = 0 OR i = 50500 THEN 'IS' ELSE 'FR' END, CASE WHEN i % 3 = 0 THEN i / 3 END FROM generate_series(1, 51000) i;

CREATE TABLE events (id integer PRIMARY KEY, user_id integer, kind text NOT NULL, created_at timestamp NOT NULL, payload text NOT NULL);
INSERT INTO events
SELECT i, CASE WHEN i % 1000 <> 0 THEN 1 + (i::bigint * 7919) % 300000 END, (ARRAY['click', 'view', 'login', 'refund'])[1 + i % 4],
       timestamp '2026-01-01' + i * interval '40 seconds', 'payload ' || i
FROM generate_series(1, 600000) i;
CREATE INDEX events_user_id ON events (user_id);
CREATE INDEX events_kind_created_at ON events (kind, created_at);

CREATE TABLE products (id integer PRIMARY KEY, name text NOT NULL, category text NOT NULL, price numeric(10,2) NOT NULL);
INSERT INTO products
SELECT i, (ARRAY['Lamp', 'Chair', 'Table', 'Shelf'])[1 + i % 4] || ' ' || i, 'category ' || i % 50, (i % 20000) / 100.0
FROM generate_series(1, 200000) i;
CREATE INDEX products_name ON products (name);
"""


def connexion():
    """Connexion de l'agent à la base `demo` : une requête de plus de 20 s est coupée."""
    return psycopg.connect(
        **HOTE, dbname="demo", user="agent", password=os.environ["POSTGRES_PASSWORD"], autocommit=True,
        # pas de parallélisme : des plans plus simples à lire et des temps plus stables
        options="-c statement_timeout=20000 -c max_parallel_workers_per_gather=0",
    )


def nettoyer(requete, debuts):
    """Retire le `;` final. Refuse plusieurs commandes d'un coup, ou un autre début que `debuts` (tuple en minuscules)."""
    propre = requete.strip().rstrip(";").strip()
    if ";" in propre:
        raise ValueError("une seule commande SQL à la fois, sans ;")
    if not " ".join(propre.lower().split()).startswith(debuts):
        raise ValueError(f"la commande doit commencer par : {', '.join(debuts)}")
    return propre


def schema(demo):
    """Tables, colonnes et index de la base, en texte pour le prompt."""
    lignes = []
    for table, colonnes, n in demo.execute(
        """SELECT c.relname, string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
                                       || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END, ', ' ORDER BY a.attnum),
                  c.reltuples::bigint
           FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
           WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
           GROUP BY c.relname, c.reltuples ORDER BY c.relname"""):
        lignes.append(f"{table} ({colonnes}) -- {n} rows")
    lignes += [r[0] for r in demo.execute("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY indexname")]
    return "\n".join(lignes)


def creer():
    mdp = os.environ["POSTGRES_PASSWORD"]
    with psycopg.connect(**HOTE, dbname="postgres", user="postgres", password=mdp, autocommit=True) as admin:
        if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = 'agent'").fetchone():
            admin.execute("CREATE ROLE agent LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
        admin.execute(sql.SQL("ALTER ROLE agent PASSWORD {}").format(sql.Literal(mdp)))
        admin.execute("DROP DATABASE IF EXISTS demo WITH (FORCE)")
        admin.execute("CREATE DATABASE demo OWNER agent")
    with connexion() as demo:
        demo.execute("SET statement_timeout = 0")
        demo.execute("SET search_path = public")
        demo.execute(TABLES)
        demo.execute("VACUUM ANALYZE")
        print(schema(demo))


if __name__ == "__main__":
    creer()
