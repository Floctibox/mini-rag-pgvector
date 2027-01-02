# mini-rag-pgvector

A RAG over the PostgreSQL documentation, built by hand (no LangChain) with PostgreSQL + pgvector.

The first version lost its benchmark against the LLM alone. The second one wins it: **28 correct answers out of 30, against 14 for the same model without documentation.** Most of the gain comes from what the model cannot know, such as PostgreSQL 19 features.

On top of it, a first **SQL agent**: it takes a slow query, reads its plan, searches the documentation, and tests its fix on a throwaway database. Code, not the model, decides whether the fix is proven.

> **In progress:** a benchmark of four approaches (LLM alone, basic RAG, RAG v2, agent) on 100 SQL queries. After 23 queries, the agent leads with 21 right answers, against 15 for the LLM alone. See [Benchmark](#benchmark-in-progress-23-of-100).

## Progress so far

| | Test | LLM alone | This project |
|---|---|---|---|
| v1, basic RAG | 15 SQL queries | **11.5** | 8 |
| v2, hybrid RAG | 30 documentation questions | 14 | **28** |
| Benchmark, 23 of 100 queries | SQL queries on PostgreSQL 19 | 15 | RAG v2: 18, agent: **21** |

The three tests are different, so compare the scores within a row, not between rows.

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

## Project layout

```text
base.py, llm_client.py   shared: embedding model, database connection, LLM client
v1/                      first RAG: ingestion, search, answers, evaluation
v2/                      hybrid RAG, SQL agent and its throwaway database, benchmark
donnees/                 test questions and results (JSON)
notebooks/               work log, step by step (in French)
```

Run every command from the root of the project.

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
python -m v2.corpus_v2           # 315 pages, with a pause between requests
python -m v2.ingestion_v2        # 1,907 sections, 7,797 chunks
python -m v2.rag_v2 "How can I shrink a bloated table without blocking reads and writes?"
```

4. For the agent, create the throwaway database (2.65 million rows), then give it a query:

```bash
python -m v2.base_demo
python -m v2.agent "SELECT id, total FROM orders WHERE customer_id = 42"
```

This database runs PostgreSQL 19 in its own container, apart from the documentation index (PostgreSQL 18 with pgvector). `v2/base_demo.py` also creates the limited role `agent`.

The first version still runs: `python -m v1.ingestion`, then `python -m v1.rag "..."` and `python -m v1.evaluer`.

## Results

### Does the RAG beat the LLM alone?

30 questions. Each answer is graded by code, against facts that must appear in it (`donnees/duel.json`).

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

Smaller chunks came from a v1 experiment: for the same amount of text sent (~1,000 tokens), recall went from 80% to 93% with chunks of 100 tokens instead of 200 (`notebooks/J11-evaluation.ipynb`).

## Limits

- 30 questions and a single run: a trend, not proof. Half the questions target recent features or exact names, which favors the RAG.
- The grader looks for expected words, so it can be wrong both ways. Reading the answers showed three mistakes, all on the LLM alone: two wrong answers accepted, one correct conclusion rejected. Some accepted RAG answers also contain a wrong detail. The scores are left as computed.
- In the benchmark run, the reranker only received the 5 hybrid results and changed their order. `v2/rag_v2.py` sends them in hybrid order.
- Most test questions were drafted with an AI assistant, which also graded the v1 SQL answers.
- One answer of the LLM alone was empty: it reached the token limit while reasoning. It counts as wrong.

- The agent proves its SQL, not its explanations. In 2 of the 4 fixes, it cited the documentation without having searched it.
- "Same rows" is checked on the test data only, and row order is not compared. It can prove a rewrite wrong, not prove it right in every case.

## Benchmark (in progress, 23 of 100)

Four approaches get the same slow or healthy queries, and the same code judges them all:

| | Gets | Search |
|---|---|---|
| A | the schema and the query | none |
| B | the same + excerpts, 2,000 tokens max | semantic |
| C | the same + full sections, 2,000 tokens max | hybrid (RAG v2) |
| D | the same + tools | the agent searches when it wants to |

For B and C, the model first turns the SQL query into a documentation question, and both use the same one. An answer counts only if the judge measures it on the test database: same rows, same order if the query sorts them, at least twice as fast. For healthy queries, the right answer is to change nothing.

25 of the 100 queries target recent planner changes (mostly version 19, a few from 17 and 18), where the model's knowledge is likely out of date. Some no longer need a fix; the others look the same but still do:

| Query | PostgreSQL 18 | PostgreSQL 19 | Right answer in 19 |
|---|---|---|---|
| `id NOT IN (SELECT id FROM jobs)` | over 20 s | 0.24 s | leave it alone |
| join on `IS NOT DISTINCT FROM`, both columns `NOT NULL` | 3.5 s | 1 ms | leave it alone |
| join on `IS NOT DISTINCT FROM`, one nullable column | 3.5 s | 2.5 s | rewrite it |
| `coalesce(name, '') = ...`, column `NOT NULL` | 17 ms | 0.05 ms | leave it alone |
| `coalesce(user_id, 0) = ...`, nullable column | 38 ms | 42 ms | rewrite it |

These queries were chosen because documentation should help there, so they get their own line in the results.

| 100 queries | | Right answer |
|---|---|---|
| Common problems | 15 | fix |
| Harder ones: joins, windows, expressions, sort order, hidden casts | 37 | fix |
| Healthy queries | 23 | leave alone |
| Recent planner changes | 25 | 12 fix, 13 leave alone |

Every query to fix has a reference solution that passes the judge on PostgreSQL 19. The order is shuffled, so partial results already mix all four families.

### First results (January 2, 2027)

23 queries done by all four approaches, one run each. The free Groq plan allows about 12 queries a day, so the rest follows day by day.

| | A: LLM alone | B: basic RAG | C: RAG v2 | D: agent |
|---|---|---|---|---|
| **Right answers (23)** | 15 | 16 | 18 | **21** |
| Queries to fix (11) | 10 | 9 | 9 | 10 |
| Queries to leave alone (12) | 5 | 7 | 9 | **11** |
| *of which recent planner changes: 6 queries* | 2 | 2 | 4 | 5 |
| Average tokens per query | 1,244 | 4,295 | 3,918 | 5,197 |

The recent planner changes are also counted in the two lines above them: 1 to fix, 5 to leave alone.

What these first queries suggest:

- **Everyone can fix a slow query.** The four approaches are within one point of each other there.
- **The gap comes from knowing when to do nothing.** The LLM alone changes 6 of the 12 healthy queries, and gives no answer on a seventh. These changes are useless rather than harmful: on the test data, no approach has returned different rows or invalid SQL so far.
- **The agent wins by measuring, more than by reading.** It searched the documentation on only 7 of the 23 queries.

Read this with care:

- 23 queries and a single run: a trend, not a ranking.
- The agent has two advantages on healthy queries: it can time the query, and its instructions tell it to leave anything under 1 ms alone.
- Two answers were empty because the model used all its tokens while reasoning (A and D, same query). One call of B was refused by the API. All three count as wrong.

An earlier trial on 16 queries, on PostgreSQL 18, showed four measurement flaws, fixed before this run: raw SQL made a poor search query, B received more text than C, the agent had a lower token limit, and correct sources were rejected because of their format. Its scores are not a result (raw data in `donnees/benchmark_essai.json`, details in `notebooks/J15-benchmark.ipynb`).

Known limits: the queries are written with an AI assistant, only the agent can run queries on the database, and a fix close to the "twice as fast" threshold can pass on one machine and fail on another.

```bash
python -m v2.benchmark        # resumes where it stopped, until the daily Groq limit
```

The notebooks (`notebooks/`, `J8` to `J15`, in French) show the work step by step. The PostgreSQL documentation is downloaded by the scripts, not included in this repository.
