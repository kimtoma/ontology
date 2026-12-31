# The 5-minute tour

**English** | [한국어](QUICKSTART.ko.md)

One pass through everything Ontology does, on one sample company: data goes in, a model reads
it into an ontology, a person confirms, and questions are answered with their evidence. Do one
thing on each page and move on. The [guide](GUIDE.md) has the details.

The sample is a fictional trading company, "한빛상사" (its content is Korean): three tables of
customers, contracts and invoices (source `quick`) and five policy documents (source
`quick-docs`; without the kordoc document engine only the two Markdown ones are read).

## Before you start (open a project with the sample built)

The five minutes are measured with the sample already built. Do the one row that fits you.

| Where you are | What to do | Time |
|---|---|---|
| You received an invitation link | Open it, set a password and sign in, then pick the project that holds the sample in the **project switcher** at the top of the sidebar | 1 min |
| Installed, with an empty project | Click the **Try with sample data** card on the start page (from a terminal: `uv run onto samples try`) | about 2 min |
| Not installed yet | `scripts/bootstrap.sh --yes --provider claude` | about 10 min (up to 16 on a first run) |

On an installation with accounts, your role decides how far you can go: a viewer reads stops 1
to 5 and 7, a reviewer also does stop 6, an editor does everything. A button your role cannot
use is dimmed.

## The tour

Every stop is a page in the sidebar; Graph is a view of the Ontology page. The screenshots
show the sample right after its build.

### 1. Overview (30 seconds): what needs me now

![Overview](screenshots/tour-overview.png)

- The strip at the top names the live revision. The line under it lists what needs doing (a
  changed source, decisions not applied yet, an export that is behind) or says there are no
  warnings.
- Look at the **Trust** bar: how many concepts a person confirmed or came from table data,
  and how many a model extracted.
- Scroll to **Needs your confirmation**: the count per category and the first items, which
  you can accept or reject right there.

### 2. Sources (30 seconds): what was read

![Sources page](screenshots/tour-sources.png)

- Two rows: `quick` (tables) and `quick-docs` (documents), each with its kind, its state and
  the result of the last build.
- Your own data comes in the same way, with **Add source** on this page.

### 3. Ontology (1 minute): what was found

![A concept opened on the Ontology page](screenshots/tour-ontology.png)

- Type `계약` (contract) in the search box.
- Open a concept with the **aligned** badge: a term from the tables and a concept from the
  documents that were recognised as the same thing.
- In its sheet, read the definition, the **synonyms**, the table columns and the
  **evidence**: the exact sentences, with the document and page. Every concept can be traced
  back to its origin like this.

### 4. Graph (30 seconds): how it connects

![Graph, Explore view](screenshots/tour-graph.png)

- On the Ontology page, open **Graph** in the view strip (Catalog, Graph, Changes, Quality,
  Exports).
- In the **Explore** view, double-click a neighbour of the concept in the middle to move
  there.
- Switch to **Mind map** with the view buttons on the left to see the whole ontology at once.

### 5. Workbench (1 minute): ask

![A Workbench answer with its evidence panel](screenshots/tour-playground.png)

- In the **Ask** mode (the other tabs are SQL, SPARQL and Verify), type `연체는 언제 되나요?`
  ("When is an invoice overdue?") in the input box and press Enter, or click one of the
  example questions.
- Click a citation number in the answer. The concept's definition and evidence sentences open
  in the panel on the right, so you can check which sentence of which document the answer
  came from.

### 6. Review and apply (1 minute): a person decides

![A card on the Review page](screenshots/tour-review.png)

- On the **Review** page, open a tab that has a count (**Proposals**, **Relations**,
  **Unaligned** and so on) and read one card: how the model linked a document concept to a
  table concept, why, and the sentences behind it.
- Press **Accept** (key `a`) or **Reject** (`r`). The decision is recorded with your name and
  the time.
- Press **Apply** in the banner. A new revision is written from the decisions (under a second
  on the sample).
- On the **Ontology** page, the **Changes** view shows what just changed.

If no tab has anything waiting, read the **Merged** tab instead: what the model merged by itself.

### 7. Evaluation (30 seconds): how far to trust it

![Evaluation page](screenshots/tour-eval.png)

- The **Evaluation** page holds a list of labelled claims (20 for the sample; if it is empty,
  the load-sample button fills it).
- The **Latest run** card has the accuracy, and the table under it the result per claim:
  expand a row for the quoted evidence, or show only the **Wrong** ones. If there is no run
  yet, press **Run evaluation**; you do not have to wait for it.

## What you just saw

```
add or change sources -> build -> review -> apply -> ask and export
```

A model reads and proposes, a person confirms and the result is kept as a revision, and every
answer cites its evidence. Running this cycle on your own data is the next step.

## Where to go next

| You want to | Read |
|---|---|
| Bring your own files and tables | [Guide, chapter 6](GUIDE.md#6-bring-your-own-data) |
| Export the result as RDF/OWL and more | [Guide, Exports](GUIDE.md#exports) |
| Connect an agent such as Claude Code | [Guide, Connect other agents](GUIDE.md#connect-other-agents) |
| Invite colleagues and set roles | [Guide, chapter 9](GUIDE.md#9-sign-in-and-accounts) |
| Fix results that look wrong | [Guide, chapter 10](GUIDE.md#10-when-results-look-wrong) |
