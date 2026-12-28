# mini-rag-pgvector

A small RAG over the PostgreSQL 18 documentation, built by hand (no LangChain) with PostgreSQL + pgvector.
It answers with cited sources, refuses when the documentation does not cover the question, and comes with an evaluation, including a benchmark that it lost.

## Example

```text
> python rag.py "How do I create an index without blocking writes?"

Use the CONCURRENTLY option with CREATE INDEX. [...] [1][4]

[1] sql-createindex (chunk 33) https://www.postgresql.org/docs/18/sql-createindex.html
[4] sql-createindex (chunk 17) https://www.postgresql.org/docs/18/sql-createindex.html

> python rag.py "What is the capital of Australia?"

The provided documentation does not answer this question.
```

(Answer shortened.)

## How it works

```mermaid
flowchart LR
  D[20 doc pages] --> C[Chunks of 200 tokens, overlap 40]
  C --> E[Embeddings, all-MiniLM-L6-v2]
  E --> P[(PostgreSQL + pgvector)]
  Q[Question] --> S[Top 5 chunks by cosine distance]
  P --> S
  S --> L[LLM, gpt-oss-20b on Groq]
  L --> A[Answer, citation numbers checked by code]
```

## Run it

You need Docker, Python 3.12+, a Groq API key and a Gemini API key (both clients are created at startup; `rag.py` uses Groq).

1. Copy `.env.example` to `.env`, then fill in the password and the two keys.
2. Start the database and install the packages:

```bash
docker compose up -d
python -m venv .venv
.venv\Scripts\activate        # Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
```

3. Download the pages, build the index, then ask and evaluate:

```bash
python ingestion.py
python rag.py "Can PostgreSQL answer a query without reading the table at all?"
python evaluer.py
```

## Results

### Retrieval: is the right page in the top k?

15 questions, one expected page each.

| Text sent to the LLM | 200-token chunks | 100-token chunks |
|---|---|---|
| ~200 tokens | 53% (k = 1) | 60% (k = 2) |
| ~600 tokens | 73% (k = 3) | 87% (k = 6) |
| ~1,000 tokens | 80% (k = 5) | **93%** (k = 10) |
| ~2,000 tokens | 87% (k = 10) | 100% (k = 20) |

For the same amount of text, smaller chunks have better recall. One question is worth 6.7 points, so the gap at ~1,000 tokens is two questions. `rag.py` and `evaluer.py` still use 200-token chunks; the comparison is in `J11-evaluation.ipynb`.

### Answers

On 13 questions: 3 correct refusals out of 3 off-topic questions, 1 wrong refusal out of 10 (the right page was ranked 6th), no invented citation number. About $0.0003 per question.

### Does RAG help to optimize SQL?

Same model, same instructions, 15 SQL cases. A is the LLM alone, B is the LLM with 10 chunks of 100 tokens.

| | A: LLM alone | B: with RAG |
|---|---|---|
| Common problems (7) | 5.5 | 6 |
| Precise documentation points (5) | 3 | 2 |
| Nothing to change (3) | 3 | 0 |
| **Total (15)** | **11.5** | **8** |
| Median latency | 0.56 s | 1.1 s |
| Average tokens per case | 814 | 2,272 |

RAG did not help here. Most of the gap comes from queries that were already fine: A said so, while B suggested forcing an index or adding a useless one. On the other 12 cases, the two are almost equal (8.5 against 8).

## Limits

- Small test sets and a single run: these are trends, not proof.
- The SQL cases, and 5 of the 15 retrieval questions, were written by an AI assistant (Claude), which also graded the SQL answers.
- Grading was only partly blind: answers were shuffled, but only B cites excerpts. The five "precise" cases were written from the same documentation, which should favor B.
- One SQL case got no answer from either system: the model looped in its reasoning until the token limit. It counts as 0 for both.
- The code checks that a cited excerpt exists, not that it supports the claim.

## Next

- C: hybrid search + reranking.
- D: an agent that reads `EXPLAIN` and tests its fix before suggesting it.

The notebooks (`J8` to `J11`, in French) show the work step by step. The PostgreSQL documentation is downloaded by `ingestion.py`, not included in this repository.
