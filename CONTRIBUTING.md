# Contributing

Thanks for your interest. Ontology is a small MVP, so issues and focused pull requests
are the most helpful contributions.

## Set up

```bash
git clone --recurse-submodules https://github.com/kimtoma/ontology.git
cd ontology
uv sync
```

The Quickstart in the [README](README.md) brings up a full local stack (Postgres,
Ollama). The unit tests need neither.

## Before you open a pull request

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -q
cd ui && pnpm install && pnpm lint && pnpm test && pnpm build
```

- Integration tests use a real Postgres and Ollama, and run only with
  `ONTOLOGY_INTEGRATION=1 uv run pytest -m integration`. Please run the ones related
  to your change if you can.
- If you change `ui/`, rebuild the committed bundle with `uv run onto tools build-ui`
  and commit `ontology/web/static/dist/` in the same pull request.
- If `ui/pnpm-lock.yaml` changes, regenerate `docs/licenses/ui-bundle.md` and commit it
  with the lockfile: run `pnpm install --frozen-lockfile` and then `pnpm licenses:generate`
  in `ui/` (or `node scripts/ui-licenses.mjs` from the repository root). Add
  `--check` to the node command to only verify that the file is up to date.
- If you change a prompt, a schema or a file of `samples/quickstart/`, re-record the answers
  that "Try with sample data" replays: `uv run onto up`, then
  `uv run python scripts/record_sample_replay.py --set quickstart` (a real build with your
  chat provider, about 10 minutes with the claude CLI; it rewrites
  `ontology/samples_data/llm_replay/quickstart.jsonl.gz`). Check it with
  `uv run onto demo --fast --replace`: the build log ends with how many calls were replayed
  (147 of 150 at the time of writing). An outdated recording is not wrong, only slower.
  Evaluation sets live in `ontology/samples_data/verify_eval_<set>.json`.
- Documentation screenshots (`docs/screenshots/*.png` and `*.ko.png`, 1280x800, light theme,
  at most 300 KB each) and the product page's media (`site/media/`: the hero and tour
  recordings in the light theme, their posters and caption times, the four hero stills in
  both themes) come from one script, run against an instance that holds only the quickstart
  sample (built with kordoc installed, review items pending, one evaluation run finished):
  `uv run python scripts/site_media.py --base http://127.0.0.1:7800`. `--only
  videos|stills|docs|first-run|<recording>` and `--lang ko|en` redo a part; `--only first-run
  --fresh-project <slug>` takes `home-start` and `home-building` in a project with no source
  yet. Then run `uv run python site/og.py` (link-preview cards) and `python3 site/build.py`.
  What is on screen becomes public: never record an instance with real data, and look at
  every image and clip before you commit it (no skeletons or loading states in frame). When
  the sample or a recording changes, bring the numbers in the product page's captions
  (`site/src/index.html`, `site/src/en.json`) in line.
- Never edit `vendor/auto-ontology`. It is the unmodified NVIDIA Auto Ontology submodule;
  work around engine behaviour in `ontology/` and pin the behaviour with a test.
- New Python files start with `# SPDX-License-Identifier: MIT`.
- Keep user-facing text in English. Prompts and sample data may stay in Korean.
- Never commit `.env`, API keys, or data from `data/` or `exports/`.

## Licence

By contributing you agree that your contribution is licensed under the MIT License of
this repository.
