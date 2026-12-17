# Evidence

A [Stemma](https://github.com/DocumentDrivenDX) project that backs the citations in `docs/helix/`.

What is committed: the source records, the short cited passages and the citation records.
What is not: the full converted text of third-party pages (`sources/`), which is ignored by git.
Without `sources/`, Stemma cannot compare a passage with its page, so `check` reports them missing until you restore them:

    stemma ingest --actor person:<you> --plan fetch-plan.json --fetch --project .

Pages change. A restored page that differs from the one the passages were taken from is reported as changed, and each passage should then be read again.
