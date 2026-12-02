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
  `?lang=ko` for Korean, at most 300 KB each) come from a running instance with the hanbit
  sample built and an evaluation run. `tests/test_ui_smoke.py` (`ONTOLOGY_INTEGRATION=1
  ONTOLOGY_SCREENSHOTS=1 uv run pytest -m integration -k screenshot`) takes `home`,
  `overview`, `review`, `ontology`, `graph`, `home-building` and `home-start`; `eval` and the
  "Try with sample data" version of `home-building` are taken the same way by hand (one
  fresh empty project per language). Wait for the real content (no skeletons or loading
  states in frame) and look at every image before you commit it.
- Never edit `vendor/auto-ontology`. It is the unmodified NVIDIA Auto Ontology submodule;
  work around engine behaviour in `ontology/` and pin the behaviour with a test.
- New Python files start with `# SPDX-License-Identifier: MIT`.
- Keep user-facing text in English. Prompts and sample data may stay in Korean.
- Never commit `.env`, API keys, or data from `data/` or `exports/`.

## Licence

By contributing you agree that your contribution is licensed under the MIT License of
this repository.
