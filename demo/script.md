# SQLTexter demo: narration script

Video: `demo/sqltexter_demo.mp4` (2:22, no captions). Timestamps come from `demo/sqltexter_demo.cues.json`, which was written by the same recording run.

Read at a relaxed pace of about 140 words per minute. Each block's narration fits its time window with a little slack. If you fall behind, drop the sentences in *italics*; they are optional.

---

### 0:00 – 0:06 · Title

**On screen:** the SQLTexter chat screen, empty.

> This is SQLTexter, our Text2SQL system. You ask a database a question in plain English, and it answers.

### 0:06 – 0:12 · The problem

**On screen:** the same screen.

> The hard part is writing SQL that actually runs and returns the right answer. That means finding the right tables and columns, and how to join them.

### 0:12 – 0:24 · Step 1: connect a database

**On screen:** the "Connect to Database" dialog opens. SQLite is chosen and the file path is typed in.

> Step one: connect a database. We use pets_1 from the Spider benchmark, which has students and their pets. We pick SQLite and give the file path. *SQLite files are always opened read-only.*

### 0:24 – 0:35 · Building the schema graph

**On screen:** the loading steps tick off in the dialog.

> SQLTexter reads the tables, columns, and primary and foreign keys from the database. Each table and column gets a short description and a vector embedding, and everything is stored as a graph in FalkorDB, with foreign keys as edges.

### 0:35 – 0:42 · Connected

**On screen:** the dialog closes, and pets_1 is picked from the database menu.

> The schema graph is built. We select pets_1 as the active database.

### 0:42 – 0:50 · Step 2: ask a question

**On screen:** the question is typed: *"What are the first names of students who have a cat as a pet?"*

> Step two: ask a question. Notice that it names no tables and no columns. It is just ordinary English.

### 0:50 – 1:14 · What the pipeline does

**On screen:** the question is sent and progress steps appear in the chat.

*(0:50)*
> First, a relevancy check: can this database answer the question at all?

*(0:55)*
> Next, schema selection. A vector search over the graph finds matching tables and columns. Foreign-key paths then add any table needed to join them.

*(1:00)*
> The language model writes the SQL from that focused part of the schema, not from the whole database.

*(1:05)*
> Before running it, sqlglot checks that the query only reads data. If execution fails, one repair call gets a chance to fix it.

*(1:10)*
> *Then the query runs.*

### 1:14 – 1:22 · The generated SQL

**On screen:** the "Generated SQL Query" card.

> Here is the SQL. It is a three-table join, Student to Has_Pet to Pets, and the join conditions come straight from the foreign keys in the graph.

### 1:22 – 1:32 · Result and answer

**On screen:** the results table (one row, *Linda*), then the plain-English answer below it.

> It ran on the database and found one student with a cat: Linda. SQLTexter also explains the result in plain English.

### 1:32 – 1:39 · Schema highlight

**On screen:** the schema panel opens with the three tables highlighted and arrows between them.

> We can also see the query in the schema graph. These are the three tables it used, and the arrows are the foreign keys the join followed.

### 1:39 – 1:46 · Step 3: how accurate is it?

**On screen:** the Benchmark results page.

> Step three: how accurate is it? We tested 500 Spider questions on databases the system never saw during tuning.

### 1:46 – 1:55 · The three methods

**On screen:** the three headline numbers and the accuracy table.

> We score by execution: does the SQL return the same rows as the correct query? A classical nearest-neighbour baseline gets 14.6 percent. An LLM given the whole schema gets 72.6. Our graph pipeline gets 69.6.

### 1:55 – 2:03 · The hypothesis

**On screen:** the page scrolls to "Pre-registered hypothesis".

> We predicted the graph pipeline would win by at least five points. It did not: it came out three points lower, so the hypothesis is not supported.

### 2:03 – 2:11 · Why

**On screen:** the same section.

> Spider databases are small, so trimming the schema helps less. Also, seventeen questions were wrongly rejected as off-topic. *On large real-world databases, schema selection should matter more.*

### 2:11 – 2:18 · Classical classifiers

**On screen:** the "Classical structure classifiers" table.

> Finally, our classical classifiers predict the shape of the SQL, such as joins, grouping and difficulty, from the question alone. All of them beat the majority baseline.

### 2:18 – 2:22 · Close

**On screen:** the final view.

> That's SQLTexter. Thank you.

---

## Notes for recording the voice-over

- **The query wait is the only part that varies between runs.** The stretch from 0:50 to 1:14 contains the real LLM call. If you re-record the video, regenerate the timestamps with:
  ```bash
  uv run python scripts/record_demo.py --no-captions
  ```
  It rewrites `demo/sqltexter_demo.cues.json`. Then shift the blocks above to match.
- **One short fast-forward.** Around 1:11–1:13 the remaining LLM wait plays at 4× speed with no on-screen badge. If you want to be fully transparent, say so: *"we've sped up the wait slightly."*
- **The answer's wording varies.** The LLM phrases the plain-English answer differently each run, so the narration doesn't quote it. The SQL and the result (Linda) are stable.
- **To add narration in post:**
  ```bash
  ffmpeg -i demo/sqltexter_demo.mp4 -i narration.m4a -c:v copy -c:a aac -shortest demo/sqltexter_demo_narrated.mp4
  ```
