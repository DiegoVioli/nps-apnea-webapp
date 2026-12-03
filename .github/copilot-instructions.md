## Codebase Graph (Graphify)
- For cross-file questions, architecture, dependencies, or locating where models, views, templates, or payment/balance logic live, check `graphify-out/GRAPH_REPORT.md` first or run scoped graph commands (`graphify query "<q>"`, `graphify path "<A>" "<B>"`, `graphify explain "<concept>"`) instead of broad text searches.
- Do NOT open or read the full `graphify-out/graph.json` file into context, and do not rely on `graphify-out/graph.html`.
- Open source files directly only when (a) editing/debugging specific code, (b) the graph/report lacks needed detail, or (c) `graphify-out/` is missing or stale (in which case run `graphify update .` or `/graphify`).
- For edits on an already open file, edit directly without querying the graph first.