# mini-rag-pgvector

A RAG over the PostgreSQL documentation, built by hand (no LangChain) with PostgreSQL + pgvector.

The first version lost its benchmark against the LLM alone. The second one wins it: **28 correct answers out of 30, against 14 for the same model without documentation.** Most of the gain comes from what the model cannot know, such as PostgreSQL 19 features.

On top of it, a first **SQL agent**: it takes a slow query, reads its plan, searches the documentation, and tests its fix on a throwaway database. Code, not the model, decides whether the fix is proven.

## Example

Same model, same instructions, same question. Answers from the benchmark run:

```text
Question: What is the default value of default_toast_compression?

LLM alone   Its default value in PostgreSQL 19 is the string "pglz".            wrong, true until PostgreSQL 18
With RAG    default_toast_compression defaults to lz4 when PostgreSQL is
            compiled with LZ4 support [...]                                      correct
```

## How it works (v2)

```mermaid
flowchart LR
  D[314 doc pages, PostgreSQL 17 to 19] --> S[Sections, split on headings]
  S --> C[Chunks of ~100 tokens, code blocks never cut]
  C --> P[(PostgreSQL: pgvector + tsvector)]
  Q[Question] --> V[Semantic top 20]
  Q --> K[Keyword top 20]
  P --> V
  P --> K
  V --> F[Rank fusion, top 5]
  K --> F
  F --> X[Full parent sections, 2,000 tokens max]
  X --> L[LLM, gpt-oss-20b on Groq]
  L --> A[Answer + pages used]
```

- **Search small, send big**: small chunks give precise vectors, full sections give the model enough context.
- **Two searches**: embeddings find the meaning, `tsvector` finds exact names. Reciprocal rank fusion merges ranks, since the two scores are not on the same scale.

## The agent

```text
SELECT count(*) FROM orders WHERE date_trunc('day', created_at) = '2026-03-01'

expliquer   sequential scan, 996,544 rows read for nothing
tester      created_at >= '2026-03-01' AND created_at < '2026-03-02'
            54.2 ms -> 0.34 ms, same rows
verdict     corrigee (fixed)
```

The model picks between three tools, and the code runs them:

- `expliquer`: runs `EXPLAIN ANALYZE` and sums up the plan.
- `chercher_doc`: the hybrid search above.
- `tester`: measures the query, applies the index or the rewrite, measures again, compares the rows both ways with `EXCEPT ALL`, then rolls everything back.

A fix only counts if `tester` shows the same rows and a query at least twice as fast. The model's SQL runs with a limited role, in a separate database, one command at a time.

## Run it

You need Docker, Python 3.12+, a Groq API key and a Gemini API key (both clients are created at startup; only Groq is used to answer).

1. Copy `.env.example` to `.env`, then fill in the password and the two keys.
2. Start the database and install the packages:

```bash
docker compose up -d
python -m venv .venv
.venv\Scripts\activate        # Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
```

3. Download the pages, build the index, then ask:

```bash
python corpus_v2.py           # 315 pages, with a pause between requests
python ingestion_v2.py        # 1,907 sections, 7,797 chunks
python rag_v2.py "How can I shrink a bloated table without blocking reads and writes?"
```

4. For the agent, create the throwaway database (1.8 million rows), then give it a query:

```bash
python base_demo.py
python agent.py "SELECT id, total FROM orders WHERE customer_id = 42"
```

`base_demo.py` also creates the limited role `agent` and stops other roles from connecting to the `rag` database.

The first version still runs: `python ingestion.py`, then `python rag.py "..."` and `python evaluer.py`.

## Results

### Does the RAG beat the LLM alone?

30 questions. Each answer is graded by code, against facts that must appear in it (`duel.json`).

| | LLM alone | RAG v2 |
|---|---|---|
| Common questions (15) | 12 | 14 |
| New in PostgreSQL 17 to 19 (9) | 1 | **8** |
| Exact names (6) | 1 | **6** |
| **Total (30)** | **14** | **28** |
| Average tokens per question | 1,412 | 2,108 |
| Total cost | $0.0145 | $0.0134 |

The RAG reads more tokens but costs about the same, because the LLM alone uses more output tokens (reasoning included), and those are the expensive ones.

The two failures of the RAG are different: once the right page was not retrieved, once it was there but the model named the wrong lock.

### Retrieval: is the right page in the top 5?

| 30 questions | recall@1 | recall@3 | recall@5 | Median time |
|---|---|---|---|---|
| Semantic only | | | 83% | |
| Keyword only | | | 67% | |
| **Hybrid** | 57% | 83% | **93%** | 31 ms |
| Hybrid (20 candidates) + reranker | **67%** | 83% | 83% | 923 ms |

I tested a cross-encoder reranker (`ms-marco-MiniLM-L6-v2`) and did not keep it. It puts the right page first more often, but pushes three right pages out of the top 5, and it is about 30 times slower. Five results go to the LLM, so recall@5 is what matters here.

### First run of the agent

6 queries, one run: 4 slow ones, and 2 that are already fast and must be left alone.

| Query | Result | Before → after | Tokens |
|---|---|---|---|
| `lower(email) = ...` | fixed, expression index | 50.5 → 0.02 ms | 5,227 |
| `date_trunc('day', created_at) = ...` | fixed, rewritten as a range | 54.2 → 0.34 ms | 2,917 |
| `customer_id = 42` | fixed, index | 19.9 → 0.03 ms | 4,221 |
| `status = 'pending' ORDER BY id LIMIT 10` | fixed, composite index | 28.1 → 0.02 ms | 2,745 |
| 100-row table, sequential scan | left alone | | 1,687 |
| primary key lookup | left alone | | 1,488 |

These are classic problems that the model alone often solves too. This run shows that the loop and the proof work, not that the agent beats the other approaches.

## What changed since v1

| | v1 | v2 |
|---|---|---|
| Corpus | 20 pages, PostgreSQL 18 | 314 pages, PostgreSQL 19 + release notes 17, 18, 19 |
| Splitting | 200 tokens, anywhere | by section, ~100 tokens, code blocks kept whole |
| Search | semantic | semantic + keyword, merged by rank |
| Sent to the LLM | the chunks | the full parent sections |
| Against the LLM alone | lost, 8 to 11.5 out of 15 | won, 28 to 14 out of 30 |

The two benchmarks are not directly comparable. v1 was tested on 15 slow or healthy SQL queries, a topic the model already knows; the excerpts even pushed it to "fix" queries that were fine. v2 is tested on documentation questions, half of them about recent features or exact names. The lesson: RAG helps where the model lacks knowledge, not where it already has it.

Smaller chunks came from a v1 experiment: for the same amount of text sent (~1,000 tokens), recall went from 80% to 93% with chunks of 100 tokens instead of 200 (`J11-evaluation.ipynb`).

## Limits

- 30 questions and a single run: a trend, not proof. Half the questions target recent features or exact names, which favors the RAG.
- The grader looks for expected words, so it can be wrong both ways. Reading the answers showed three mistakes, all on the LLM alone: two wrong answers accepted, one correct conclusion rejected. Some accepted RAG answers also contain a wrong detail. The scores are left as computed.
- In the benchmark run, the reranker only received the 5 hybrid results and changed their order. `rag_v2.py` sends them in hybrid order.
- Most test questions were drafted with an AI assistant, which also graded the v1 SQL answers.
- One answer of the LLM alone was empty: it reached the token limit while reasoning. It counts as wrong.

- The agent proves its SQL, not its explanations. In 2 of the 4 fixes, it cited the documentation without having searched it.
- "Same rows" is checked on the test data only, and row order is not compared. It can prove a rewrite wrong, not prove it right in every case.

## Next

A benchmark of four approaches on 100 SQL queries, all judged by `tester`: LLM alone, basic RAG, RAG v2, and the agent.

The notebooks (`J8` to `J14`, in French) show the work step by step. The PostgreSQL documentation is downloaded by the scripts, not included in this repository.
