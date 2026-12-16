# Scripts and AI agents

Everything the web interface does can also be done over a token-authenticated JSON API.
Agents use the same accounts and roles as people, so what an agent may do is set by the
role of its user, and every change it makes appears in the part's change history under its
username. The full reference is the [HTTP API reference](api.md).

## Setting up an agent

1. **Create a user for the agent** (as an administrator):
   1. In the sidebar, click **Users**, then **+ Add user**.
   2. Enter a username such as `parts-agent` and a password. You need the password once, to
      sign in and create the token.
   3. Choose the **Role**. For an agent that proposes new parts for a person to review,
      choose **Drafter**: it can create parts and fill them in (suppliers, attachments, BOMs,
      KiCad mappings), on its own drafts and on drafts you open to drafters; it cannot adjust
      stock or release anything. An Editor or Administrator reviews and releases its parts.
      Choose **Read only** for an agent that only looks things up, or **Editor** to let it
      change any part and release parts. See [Users and roles](installation.md#users-and-roles).
   4. Leave **Status** as Active and save.
2. **Create the agent's API token:**
   1. In the sidebar, click **Switch user** and sign in as the agent's user.
   2. Click **My account**. Under **API tokens**, enter a name (e.g. `Parts agent`) and an
      expiry in days (`0` means it never expires), then click **Create API token**.
   3. Copy the token straight away; it is shown only once. If you lose it, revoke it and
      create a new one.
   4. Click **Switch user** to sign back in as yourself.
3. **Give the agent** the token, the app's address (e.g. `http://nas.home.arpa:8085`) and
   the [HTTP API reference](api.md). Keep the token private, like a password; for example,
   pass it to the agent in an environment variable such as `PARTS_TOKEN` rather than pasting
   it into prompts or files that are shared.

## How an agent uses the API

The agent sends `Authorization: Bearer <token>` with every request. It starts with
`GET /api/me` (its role and permissions), searches with `GET /api/parts?search=…`, reads a
part with `GET /api/parts/RES-000012-00`, and makes changes with `POST /api/action`. Every
change returns the updated part.

The [API reference](api.md) documents every endpoint and action with examples, the
permission rules, error responses and step-by-step recipes; give it to the agent to read.

## Keeping it under control

- Tokens can be given an expiry and revoked at any time under **My account**; **Last used**
  shows whether the agent is active.
- Disabling the user stops all of its tokens.
- A token cannot change passwords or create other tokens.
- While a part is a draft, any single change can be reversed with **Undo** in its change
  history; see [Change history and undo](user-guide.md#change-history-and-undo).
- Use HTTPS (via the NAS reverse proxy) if the agent reaches the app over an untrusted
  network: the token is sent with every request.

## Assigning categories to existing parts

`scripts/categories.py` gives every part a category from its prefix's list. It runs on any
computer with Python 3 (nothing to install) and talks to the app through the API. Use a
**super administrator**'s token, since only a super administrator can change a released
part's category. Each command only shows what it would do until you add `--apply`.

```bash
export PARTS_URL=http://<nas-address>:8085 PARTS_TOKEN=<token>
python3 scripts/categories.py seed --apply           # add the suggested categories to each prefix
python3 scripts/categories.py suggest > categories.csv
```

`categories.csv` lists every part with its current category and a suggested one, guessed
from its description. Correct the `category` column (blank means none), then:

```bash
python3 scripts/categories.py apply categories.csv           # what would change
python3 scripts/categories.py apply categories.csv --apply   # change it
```

`apply` adds any category in the file that its prefix does not have yet, and lists
categories that no part will use afterwards, so you can delete them under **Part prefixes**.
Every change is recorded in the part's change history.
