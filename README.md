# RAAI Agent

A local evidence-grounded research workspace for organizing RAAI project documents, finding source excerpts and preparing reviewable application drafts.

## Features

- Organize and import project documents into a versioned library.
- Search accepted evidence with SQLite FTS5, bilingual expansion and source locators.
- Plan tasks, retrieve evidence for each requirement, generate drafts with a local Ollama model and review coverage.
- Review proposed facts and source revisions before publishing a new knowledge snapshot.
- Calculate from approved cell evidence, edit and export drafts, and manage background jobs and backups.

## Repository branches

| Branch | Contents |
| --- | --- |
| [main](https://github.com/zeadhelal579-ux/raai-agent/tree/main) | Project overview |
| [frontend](https://github.com/zeadhelal579-ux/raai-agent/tree/frontend) | Original React dashboard |
| [backend](https://github.com/zeadhelal579-ux/raai-agent/tree/backend) | FastAPI, SQLite, worker, local runtime, tests and setup |
| [ai](https://github.com/zeadhelal579-ux/raai-agent/tree/ai) | Local model orchestration, retrieval, evidence verification and writing guides |
| [frontend-deploy](https://github.com/zeadhelal579-ux/raai-agent/tree/frontend-deploy) | Complete interactive portfolio showcase using fictional sample data |

## Running locally

In the prepared original project folder, run:

```bash
bash run-local.sh
```

Open http://127.0.0.1:8775/ and enter the launch code printed in the terminal. Linux requires Python 3.12, uv, Node.js, npm and Ollama. Keep your own source documents and local models in their designated directories.

The Vercel-ready showcase reuses the entire React interface with a browser-local sample adapter. It demonstrates the library, chat, citations, proposals, calculations and settings. It does not connect to the private local knowledge base or run a live model.

## Stack

React, TypeScript, Vite, FastAPI, SQLite FTS5, Python, Ollama.
