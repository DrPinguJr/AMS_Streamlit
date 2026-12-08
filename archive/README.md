# Archive

Tools that are no longer part of the AMS Workspace app. Nothing here is
registered in `workspace_pages.py`, collected by pytest, or installed by the
root `requirements.txt`.

| Folder | What it was |
|---|---|
| `Flexar/` | BlueSG vehicle route optimiser, hourly optimiser, route planner, WhatsApp request processor |
| `Lance/` | TenderBoard scraper, Sesami, Recruitment Tracker, PDF→Word converter, WhatsApp monitor |
| `tests/` | Root-level tests for the BlueSG route planner/optimiser |
| `Contracts/pages/` | The four separate contract pages, replaced by `Contracts/pages/Contract_Generator.py` |
| `Contracts/generators/` | The dedicated CFS, LOA and Service Agreement generators (their output is frozen in `tests/golden/`) |
| `Contracts/tests/`, `Contracts/README.md` | Tests and guide for those older pages and generators |
| `github-workflows/` | The TenderBoard daily email workflow (was already disabled on GitHub) |
| `docs/` | The "AMS Repository Snapshot" Obsidian notes and vault settings |
| `requirements.txt` | The full dependency list from before the archive |
| `secrets.toml.example` | Secrets used by the archived BlueSG tools (OneMap, Gemini) |

The HR RDL Management Studio and HRIQ Report Tool were deleted rather than
archived; recover them from git history (before the "Archive" commit) if needed.

## Restoring a tool

The code imports itself by its original package path (`Flexar.BlueSG...`,
`Lance.Tender...`), so restore by moving the folder back to the repo root, e.g.
`git mv archive/Flexar Flexar`, then re-add its pages to `workspace_pages.py`
and its dependencies from `archive/requirements.txt`.
