---
name: web-publish
description: Publish an HTML page, report, dashboard or presentation to the internal site Web Publisher (workai-25.mr-group.ru) with Google sign-in and access by Google groups, through the webpub command. Use when the user asks to publish a result, share it as a web page or link, put a report on the site, replace or take down a publication, or list what is published. Not for saving files to Shared Drive (that is the gdrive skill).
---

# web-publish

`webpub` puts a folder with `index.html` on the site and returns a link. Viewers sign in with Google;
who can open the page depends on the **section**. The data can come from anywhere (gdrive, a database,
local files) — this skill only publishes the finished folder.

## Sections

| Section | Who can open | Listed on the site |
|---|---|---|
| `mr` | MR only | yes |
| `all` | MR, OOM, MI (OOM and MI include **external** people) | yes |
| `oom-mr` | OOM and MR | yes |
| `mi-mr` | MI and MR | yes |
| `random` | the `random` group (one-off external people) and MR | no — only by the direct link |

**Choosing a section is the one decision that can leak data.** Rules:
- Internal work, or unsure → `mr`.
- Never pick `all`, `oom-mr`, `mi-mr` or `random` on your own guess: ask the user which audience,
  unless they named it. Before publishing there, say in one line what goes outside MR.
- `random` gets a random tail in the name automatically (`q3-report-k3f9x2m7qa`): the link is the key.

## Preparing the folder

- `index.html` at the root; every other file referenced by **relative** paths (`data/x.json`, `img/a.png`).
  Paths like `file://`, `/Users/…`, `C:\…` break for viewers — `webpub check` warns.
- Self-contained is best: inline or local CSS/JS; public CDNs work too.
- Limits: up to 500 MB and 2000 files per publication. From 200 MB, or a single data file from 50 MB,
  pages open slowly in the viewer's browser — aggregate the data before publishing.
- Do not put secrets, tokens, personal data or raw exports nobody asked for into the folder.
- Optional `publish.json` at the root: `{"title": "...", "description": "..."}`; `webpub` adds author,
  section and time itself. `--title`/`--description` do the same from the command line.

## Commands

```bash
webpub check <folder> [--section S] [--name N]          # local checks only, nothing leaves the machine
webpub publish <folder> --section S [--name N] [--title T] [--description D] [--dry-run]
webpub unpublish <section>/<name> [--dry-run]           # takes the page down (moved to _archive)
webpub list [--section S]                               # what is published, with links
webpub cleanup [--dry-run]                              # leftovers of interrupted publishes (>7 days) → _archive
webpub self-update --check                              # is there a newer webpub? (only --check is for you)
```

Add `--json` for machine output. The name defaults to the folder name (transliterated, lowercase,
`a-z0-9-`). Publishing the same section/name again **replaces** the page; the old version goes to
`_archive`. The page appears on the site about a minute after `publish`.
`publish` also moves `_staging` leftovers older than a week to `_archive` (nothing is ever deleted).

Upload speed: with gdrive 0.7.1+ the folder goes in one parallel call (~300 small files in about a
minute, gdrive prints progress); with older gdrive files go one by one (~2.5 s per file) — suggest
`gdrive self-update` to the user if a publish with hundreds of files is slow.

## Updating webpub

`webpub self-update` downloads the new release, checks `SHA256SUMS` and runs its installer — it fetches
and executes code, so **the user runs it, not you**. You may run `webpub self-update --check`; if it
reports a newer version, tell the user and suggest `webpub self-update`.

## Flow

1. `webpub check <folder> --section S` — fix errors, mention warnings to the user.
2. If the section is not `mr` or the name already exists (`--dry-run` shows `replaces`), confirm with the user.
3. `webpub publish …`.
4. Tell the user: the link, who can open it, that it appears in about a minute, how to take it down
   (`webpub unpublish S/N`). Viewers who do not have webpub (everyone on ordinary laptops, OOM, MI)
   get a browser certificate warning until they install the pilot certificate once: add this link for them —
   https://github.com/nbspgit/mr_web-published_dist/tree/main/cert (one command on Windows or macOS, no admin rights, no Python).
   If the user's own browser warns, they have not installed it yet: it comes with `webpub self-update`
   (the user runs it) or `python install.py`.

## Errors

Exit codes come from gdrive where it is involved:
- `2` — bad arguments or the folder failed the checks: fix and rerun.
- `3` — not found (no such publication, or the drive is not set up): check `webpub list`.
- `7` on a write — the write may have happened. Re-running `publish` is safe: unfinished uploads stay
  in `_staging` and never reach the site.
- `4`, `5`, `70` — sign-in, permissions or an internal error: tell the user, do not retry.
- `gdrive не найден` or the `webpub` drive is missing — gdrive is not installed or not updated:
  the user reruns the webpub installer (it offers to connect the `webpub` drive) or runs
  `gdrive self-update` / `gdrive drives-update` (agents run none of these).

Do not publish by calling gdrive on the `webpub` drive directly and do not move folders there by hand:
`webpub` keeps the order that protects the live site.
