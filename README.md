# bachman

Narrow tools that let a chat agent prepare a podcast episode for publishing, without ever holding the platform credentials.

Named after Erlich Bachman from the series Silicon Valley, because it is here for the show. It is the sibling of [Son of Anton](https://github.com/ChristianNorbertBraun/son-of-anton) and updates itself the same way.

The episode is uploaded by hand to Spotify for Creators and YouTube. The agent then finds the draft, reads the transcript and the planning document, writes title and description and, after your yes, enters them on YouTube and on Spotify together with the publish time.

## How it works

```
chat (e.g. Telegram) --> chat agent (its own unix user, any model)
                           |  MCP over HTTP, 127.0.0.1:8766, bearer token
                           v
                         bachman.service (unix user bachman)  <- holds the Spotify cookies and the Google sign-in
                           |  read-only requests
                           v
                         Spotify for Creators, Google Docs
```

- The unix user `bachman` owns the credentials. The agent's user cannot read them and only reaches Bachman through its tools.
- Bachman is plain code with no language model in it. It listens on loopback only, checks a bearer token and the `Host` header, and rejects requests that carry an `Origin`.
- `bachman/spotify.py` only reads: it refuses every operation that is not a query and contains no REST write. `bachman/google.py` only sends GET requests to Google APIs. There are three writes, each in its own module. `bachman/spwriter.py` schedules a Spotify draft with title and description; it cannot upload, delete or publish right away. `bachman/docwriter.py` adds a new episode block to the planning document: it only inserts text and styles the inserted paragraphs, and it refuses any other kind of request. `bachman/ytwriter.py` sets title, description and publish time of a private YouTube video and sends every other field back unchanged; it cannot upload, delete or publish right away.

## Tools

| Tool | What it does |
|---|---|
| `podcast_list_episodes` | Unpublished Spotify drafts first (id, length, upload date, transcript available or not), the scheduled episodes, the next episode number, the latest published titles, and the private videos on YouTube (id, length, scheduled or not) |
| `podcast_get_transcript` | Spotify's automatic transcript of one episode, in parts of 40,000 characters |
| `podcast_get_agenda` | The planning document in Google Docs: the notes of the episode in preparation, the topics of the marked episodes, the numbered outline, or one section with its text and links |
| `podcast_create_agenda` | **Writes.** Adds the notes block for a new episode to the planning document: the template kept in the document, between a `START <topic>` and an `END` line, above the newest episode |
| `podcast_draft_texts` | Lets an expert model write title and description from the transcript and the hosts' notes, which the service hands over itself, and stores the result as a draft. With `draft` and `feedback` it has a draft changed. Changes nothing on a platform |
| `podcast_schedule_youtube` | **Writes.** Sets title, description and publish time of a private YouTube video. Preview first, the write needs the confirmation code from the preview |
| `podcast_schedule_spotify` | **Writes.** Sets title, description (HTML) and publish time of a Spotify draft, optionally the paid-promotion setting. Preview first, the write needs the confirmation code from the preview |
| `trello_…` | From the Trello connector, see "Connectors": read a board and a card; with `write = true` create, move, update and comment on cards |
| `discord_…` | From the Discord connector: show the channel and its active threads; with `write = true` start a thread |
| `mail_liste`, `mail_lesen`, `mail_verschieben`, `mail_entwurf` | The podcast's mailbox: list a folder, read a mail, move one, put a draft into the drafts folder. No sending, no deleting. See "The podcast's mailbox" |
| `bachman_update_check` | Installed version, newest release, result of the last update attempt. Read-only |
| `bachman_update_apply` | Installs the newest release you published. Only on the user's request |

The next episode number is taken from published titles that start with a number and a bar, like `12 | Some title`.

Transcript parts stay below 50,000 characters on purpose: the Hermes agent moves larger MCP results into a file, and reading that file back proved unreliable.

## Spotify for Creators has no official API

Bachman uses the internal API of the web app, authenticated with the session cookies `sp_dc` and `sp_key`. This is unofficial: Spotify can change or block it at any time, and it is probably not covered by the terms of use. Use a dedicated podcast login, never a private account, because the cookies grant full access to the account.

`creators-graph.spotify.com` only accepts persisted queries, addressed by a hash. The hashes are compiled into the public web bundle. `bachman/ops.py` reads them from there and caches them in `~/.local/state/bachman/ops.json`. When Spotify deploys a new web app and a hash is rejected, Bachman rebuilds the cache once and retries.

A rejected login is not retried until the cookie files change, so a dead session cannot turn into a stream of login attempts.

## Setup

Requirements: Linux with systemd, Python 3.11+, `python3-requests` from the distribution and `bubblewrap` (for the update tests). No pip packages.

1. Create the user once, as an admin: `sudo bash setup/root-setup.sh`. It creates `bachman` without sudo, password or SSH, with home 700 and linger, plus a temporary sudoers rule so the admin can act as that user. Pass another name as the first argument if you prefer one.
2. Install the first version, as `bachman`, with [agent-tool-selfupdate](https://github.com/ChristianNorbertBraun/agent-tool-selfupdate) (it puts the newest release and the library into `~/releases/<version>+u<library>` and points `~/current` at it; the restart at the end fails until step 7, that is expected):

```
d=$(mktemp -d) && curl -fsSL https://github.com/ChristianNorbertBraun/agent-tool-selfupdate/archive/refs/tags/v1.1.0.tar.gz | tar xz -C "$d" --strip-components=1
PYTHONPATH="$d" python3 -m agent_tool_selfupdate update --repo <owner>/bachman --publisher <owner> --yes
```
3. Enter the cookies yourself: `sudo -u bachman bash ~bachman/current/setup/set-spotify-cookies.sh`. Nothing is printed.
4. Create the bearer token for the agent, as `bachman`:
   `umask 077; mkdir -p ~/.config/bachman; python3 -c "import secrets;print(secrets.token_urlsafe(48))" > ~/.config/bachman/token-merlin`
5. Copy `examples/config.toml` to `~/.config/bachman/config.toml` and fill in your repository and GitHub login. Without it the update tools are off.
6. Install the service: copy `examples/bachman.service` to `~bachman/.config/systemd/user/`, then `systemctl --user daemon-reload && systemctl --user enable --now bachman` (as `bachman`, with `XDG_RUNTIME_DIR=/run/user/<uid>`).
7. Wire the agent. For Hermes, in `config.yaml`:

```yaml
mcp_servers:
  bachman:
    url: "http://127.0.0.1:8766/mcp"
    headers:
      Authorization: "Bearer ${BACHMAN_BRIDGE_TOKEN}"
    tools:
      prompts: false
      resources: false
    sampling:
      enabled: false
    timeout: 90
    connect_timeout: 15
```

   Put the same token as `BACHMAN_BRIDGE_TOKEN` into the agent's environment and restart its gateway. A second agent gets its own token file (`token-<name>`) and its own entry. There is no `tools.include` list on purpose, so a tool that arrives with an update becomes visible without editing the config.

## The planning document (Google Docs)

Many shows keep one long document with the agenda, notes and links of every episode. `podcast_get_agenda` reads it with the Google Docs API and hands the agent only the part it needs. Link targets are written out next to their text.

- **Markers.** Put the notes of an episode in preparation between a line `START <topic>` and a line `END`. With one marked episode the tool returns exactly that part by default. With several it lists the topics of the 4 most recent ones, in document order, and the agent asks for one by topic. `section = "topics"` lists the topics of all marked episodes, and every marked episode, older ones included, can be read by its topic. A start marker without an end marker is ignored. Other marker words can be set in `config.toml`.
- **Recent episodes.** The document carries no dates, so its order decides what is recent: by default the newest marked episode is at the top. Two optional settings under `[agenda]` change that:

  ```toml
  [agenda]
  max_recent_episodes = 4          # how many marked episodes the default answer lists (1 to 100)
  sort_direction = "newest_first"  # "oldest_first" when new episodes are added at the bottom
  ```
- **Sections.** A heading starts a section, and a tab or a page break starts a page that is named after its first line. `section = "outline"` returns the numbered titles, and a title, part of a title or a number like `#12` returns one section with the deeper sections below it.

1. In the Google Cloud Console, signed in to the podcast's Google account: create a project, enable the **Google Docs API** and the **YouTube Data API v3**, set up the consent screen (audience External) and **publish it to production**, otherwise the sign-in expires after 7 days. Create an OAuth client of type **Desktop app**.
2. Store the client: `sudo -u bachman bash ~bachman/current/setup/set-google-client.sh`.
3. Sign in once: `sudo -u bachman env PYTHONPATH=/home/bachman/current python3 -m bachman google-login`. Open the printed address in a browser that is signed in to the podcast account and agree. The browser then fails to load a page on `127.0.0.1`; copy that address from the address bar and paste it into the terminal. Bachman runs on another machine than your browser, so nothing listens there, and the address carries the one-time code.
4. Put the document into `config.toml` (`[agenda] document = "..."`) and restart the service.

### A new episode from a template

Keep a template in the document between a line `TEMPLATE` and a line `TEMPLATE END` (other words can be set in `config.toml`). `podcast_create_agenda` copies its lines, puts `START <topic>` before and `END` after them and inserts the block above the newest episode (below it with `sort_direction = "oldest_first"`; the block is always put in front of an existing line, so there must be one after the last episode). Headings and lists are kept: a checklist stays a checklist (with empty boxes), a numbered list stays numbered, a bullet list stays a bullet list, each with its nesting. Other formatting is not kept. If the episode below started on a new page, it gets its page break back. The tool refuses a topic that is already marked, reads the document again after the change and reports success only when the new episode is there. The Google account needs edit rights on the document.

The sign-in asks for two things: read and write access to the account's Google Docs, and YouTube access for the planned publishing tools. Google offers no narrower YouTube scope for changing a video's title, description and publish time, which is one reason the token stays with Bachman. Only the refresh token is stored (`~/.config/bachman/google/token.json`, mode 600). Revoke it any time in the Google account under third-party access.

## Connectors

A connector is one module that knows one outside service and offers tools for it. It is written once and switched on per instance in `config.toml`:

```toml
[connectors.trello]              # the table being present switches the connector on
board = "https://trello.com/b/your-board/name"
write = true                     # also offer the tools that change something (default: false)

[connectors.devboard]            # the same connector a second time, for another account
type = "trello"
```

- The table name is the instance name. It is the prefix of the tool names (`trello_get_board`, `devboard_get_board`) and the name of the credential directory `~/.config/bachman/<instance>/`. Credentials are never in `config.toml`.
- **More than one chat client.** Every file `token-<name>` in the config directory is a client. Without further settings a client may use every tool. `[clients.<name>] tools = ["devboard"]` limits it to some groups: connector instances, `podcast` (the built-in podcast tools) and `bachman` (the update tools). A tool a client may not use looks to it like a tool that does not exist.
- **More than one instance of the program.** Another unix user runs the same code with its own `config.toml`, its own credentials and `[server] port`. Nothing has to be implemented twice: the code is shared, the keys are not.
- The podcast tools (Spotify, YouTube, the planning document) are still built in; they predate the connectors and will move.

### Trello

Create a Power-Up in the Trello account to get an API key, authorize a token for it and store both with `sudo -u bachman bash ~bachman/current/setup/set-trello-key.sh [instance]`. A token is valid for every board of the account, so use an account that only holds boards the agent may see. Key and token travel in the `Authorization` header, never in the address.

| Tool | What it does |
|---|---|
| `trello_get_board` | Every list of a board with its cards (labels, due date, checklist progress, number of comments), or the list of boards |
| `trello_get_card` | One card in full: description, checklists, attachments, latest comments |
| `trello_create_card` | **Writes.** A new card in a list named by its name |
| `trello_move_card` | **Writes.** A card to another list of its board |
| `trello_update_card` | **Writes.** Name, description or due date of a card |
| `trello_add_comment` | **Writes.** A comment on a card |

There is no tool that deletes or archives, and the connector never sends a DELETE. The writing tools have no preview step: a card can be moved back or edited again in Trello.

### Discord

Starts a public thread in one text channel, optionally with a first message. Create an application with a bot at https://discord.com/developers/applications, invite the bot to the server with exactly three permissions (View Channel, Create Public Threads, Send Messages in Threads) and store its token with `sudo -u bachman bash ~bachman/current/setup/set-discord-token.sh [instance]`. Put the channel's id into the connector's table. The bot needs no privileged intents.

| Tool | What it does |
|---|---|
| `discord_get_channel` | The channel's name and its active threads |
| `discord_create_thread` | **Writes.** A public thread with a name and an optional first message |

A thread whose name is already active in the channel is not started a second time. Messages are sent with mentions switched off, so a text can never ping `@everyone`. Nothing deletes, edits or reads messages.

## Announcing a release

With an `[announce]` section and the timer from `examples/` (`bachman-announce.service` and `.timer`, installed like the main service), Bachman starts a discussion thread when an episode is out: the thread is named like the episode, and its first message carries the links to Spotify and YouTube.

- It needs no record of what was scheduled. Every five minutes it looks at what is actually out: an episode that Spotify lists with a publish time in the past. So it also works for an episode that was scheduled by hand.
- The YouTube link is the public video with the same title. If that video is not public yet, Bachman waits (`youtube_wait_minutes`, default 60) and then posts with the Spotify link alone.
- One thread per episode: the state file remembers what is done, a thread somebody started by hand under the same name is left alone, and a first message that failed is retried without starting a second thread.
- On its first run it only sets a starting point, so episodes that were already out are not announced. Episodes shorter than `min_minutes` count as test uploads.
- `python3 -m bachman announce --dry-run` prints what it would post.

## Letting an expert write the texts

A chat agent on a small model is good at steering and bad at writing: it would have to copy the whole transcript into a request and the finished texts into the scheduling tools, and it changes text on the way. With an `[expert]` section in `config.toml`, `podcast_draft_texts` does this without the chat agent:

1. The service reads the transcript of the draft episode, the notes of the newest episodes in preparation and the next episode number.
2. It asks the expert, an MCP tool that takes a `prompt` and the name of a `skill` with the show's writing rules (built for [Gregory](https://github.com/ChristianNorbertBraun/gregory)), for the title, three other titles, the description as Markdown, as HTML for Spotify and as plain text for YouTube, the links with their origin, notes for the host and whether the episode has a sponsor spot.
3. It checks the answer with the rules the scheduling tools apply (lengths, allowed HTML, forbidden characters). An answer that fails goes back to the expert once, with the reasons.
4. It stores the result as a draft (the newest 20 are kept) and returns the title, the description, the links and the notes for the user to read.

`podcast_schedule_youtube` and `podcast_schedule_spotify` then take `draft = "d-..."` instead of a title and a description, so the texts never pass through the chat agent. The preview and the confirmation code stay. A draft is bound to its Spotify episode; `title` may still be passed to use one of the other titles.

```toml
[expert]
url = "http://127.0.0.1:8768/mcp"
skill = "podcast/shownotes"
```

The bearer token for the expert goes to `~/.config/bachman/expert/token` (`setup/set-expert-token.sh`). Everything handed to the expert is sent to the provider of its model.

## Scheduling on YouTube

`podcast_schedule_youtube` works on a video that was uploaded as **private** in YouTube Studio. It takes the video id, a title, a plain-text description and a publish time.

- **Two steps.** The first call changes nothing and returns a preview with a confirmation code. The chat agent shows the preview to the user and calls again with that code after the user's yes. The code is derived from the video, the title, the description and the time, so what is written is exactly what was shown.
- **Rules checked before anything is sent.** Title at most 100 characters and one line, description at most 5000 bytes, no `<` or `>` (YouTube rejects them), nothing from your own `forbidden` list, the time at least 15 minutes and at most a year ahead, the video private and processed. A time without an offset is meant in `[publish] timezone`.
- **Nothing else changes.** Tags, category, language and the other settings of the video are sent back as they are, because the API deletes what an update leaves out. The video stays private until YouTube publishes it at the set time.
- **Read-back.** YouTube's reads lag a few seconds behind its writes. The tool checks the answer to the update and then reads the video again, several times if needed, and says so when the new values never showed up.

A scheduled video can be rescheduled with the same tool. Taking a schedule off again is not offered; do that in YouTube Studio.

The tool uses the official YouTube Data API with the sign-in described above. An update costs 50 of the 10,000 quota units a project gets per day.

## Scheduling on Spotify

`podcast_schedule_spotify` works on an episode that was uploaded in Spotify for Creators and left as a **draft**. It takes the episode id, a title, the description as HTML and a publish time, and optionally whether the episode contains paid promotion.

- **Same two steps as on YouTube:** a preview with a confirmation code first, the write only with that code. The preview shows the description as readers will see it.
- **Rules checked before anything is sent.** The description may only use `p`, `strong`, `a`, `ul`, `ol` and `li`; a link carries exactly one attribute, `href`, with an http or https address; no other attributes anywhere. Title at most 200 characters, at most 4000 characters of visible text, nothing from your `forbidden` list, the time 15 minutes to a year ahead. The episode must be an unpublished draft with processed media, or already scheduled.
- **What is sent** is what the web app's editor sends when you press Schedule: the texts, the episode's existing type and flags, and the publish time. Spotify adds `rel` and `target` to links on its own.
- **Read-back.** The tool reads the episode again and reports success only when title, description and publish time are stored.

This part uses the unofficial internal API, see the section about it above. It was tried on a short audio draft: saving, scheduling 30 days ahead, the paid-promotion setting and taking the schedule off again all behaved as in the web app. `podcast_list_episodes` shows a scheduled episode under its own heading. Taking a schedule off is not offered by the tool; do that in Spotify for Creators.

Config and credentials live in `$XDG_CONFIG_HOME/bachman` (default `~/.config/bachman`), state in `$XDG_STATE_HOME/bachman` (default `~/.local/state/bachman`). Set the two variables in the service unit to move them.

## The podcast's mailbox

With a `[mail.<name>]` section the chat agent can look into the podcast's mailbox: list a folder, read a mail, move
one into another folder and put a draft into the drafts folder. It cannot send and cannot delete: a draft waits until
one of you sends it from a mail program, and a move never goes into a trash folder. Nothing is marked as read.

The tools, the access over IMAP and everything that stands between a mail and the chat agent are
[agent-tool-base](https://github.com/ChristianNorbertBraun/agent-tool-base) (its README, section "Mail"); their names
and texts are German. In short: a mail's text comes without HTML, without anything hidden from a human reader and
with links replaced by their host; a mail about a password, a sign-in code or a confirmation is never handed out;
every other text is first checked by a model without tools through Gregory (`gregory_check`), and without the
verdict `ok` it is held back. This lowers the chance that a mail talks the agent into something, it does not remove it.

```toml
[mail.podcast]
host = "imap.example.org"          # IMAP over TLS, port 993
user = "podcast@example.org"
clients = ["merlin"]               # the chat clients that get this mailbox
folders = ["INBOX", "Sponsoren"]   # what the tools see and may move between (default: INBOX)

[mailcheck]
url = "http://127.0.0.1:8768/mcp"  # Gregory on this machine; which model reads the mail is its [check] backend
```

Two secrets, one file each in the config directory (mode 600), never in the config: `mail-<name>.password` and
`mailcheck.token` (this service's bearer token at Gregory). `setup/set-mail-password.sh <name>` and
`setup/set-mailcheck-token.sh` store them with hidden input.

Who gets the mailbox is said in its own table: `clients` names the chat clients, and nobody else has the mail tools,
whatever `[clients]` says. A mailbox is never part of "everything" for a client without an entry there. In the
access report the four tools are the group `mail`.

## Who may do what: the access report

With an `[access]` section Bachman writes a report at every start: which chat client may use which tool, and which
credentials stand behind the tools. An overview page of another service reads it, so you can see the rights of all your
services in one place. `python3 -m bachman access` prints the same report.

```toml
[access]
dir = "/srv/agent-access"   # an existing directory this user may write to; the file is bachman.json
```

Create the directory once as root, writable for every service user but with the sticky bit, so that no user can replace
another user's file: `sudo install -d -m 1777 /srv/agent-access`. The reader must only accept a file that belongs to the
user it expects.

The report is built from the running service, so it shows what is enforced. It contains tool names, client names and,
for each credential, its name, its kind, whether it is there and the day it last changed. It never contains a secret, a
path or an id from the private config (board, channel, document). A report that cannot be written is said in the log and
does not stop the service.

Every tool has one of four classes:

| Class | Meaning | Tools |
|---|---|---|
| `own-read` | Returns only what you and the people working with you wrote | `podcast_list_episodes`, `podcast_get_transcript`, `podcast_get_agenda`, `trello_get_board`, `trello_get_card`, `bachman_update_check` |
| `foreign-read` | Returns text that strangers can influence | `discord_get_channel` (thread names come from the community), `mail_liste`, `mail_lesen` |
| `internal-write` | Changes something only your circle sees | `podcast_create_agenda`, `podcast_draft_texts`, the four writing Trello tools, `mail_verschieben`, `mail_entwurf` (a draft is not sent), `bachman_update_apply` |
| `outward-write` | Others can see the result, or it cannot be taken back | `podcast_schedule_youtube`, `podcast_schedule_spotify`, `discord_create_thread` |

## Updating

Bachman updates itself from its own releases with [agent-tool-selfupdate](https://github.com/ChristianNorbertBraun/agent-tool-selfupdate), like Son of Anton and Gregory. You publish a release on GitHub (UI or CLI) with a tag `vX.Y.Z` whose `bachman/version.py` says the same; then `python3 -m bachman update` (or "update Bachman" in the chat, via `bachman_update_apply`) installs it together with the newest release of agent-tool-selfupdate that `selfupdate.toml` allows (`~=1.1`: up to the next major). A new release of the library alone is an update too.

Since 0.14.0 the MCP protocol, the HTTP endpoint, the token files and the access report come from [agent-tool-base](https://github.com/ChristianNorbertBraun/agent-tool-base), which the agent services share. `selfupdate.toml` names its exact version; a new version of it reaches an installation with a new release of Bachman. The installed updater must be agent-tool-selfupdate 1.1.0 or newer before 0.14.0 is installed; if it is not, the update is refused and `python3 -m bachman update --to v0.13.0` as the service user brings the new updater first.

What a chat client can notice since 0.14.0: two clients may no longer share one token (the service does not start); a
request without `Content-Length`, with `Transfer-Encoding` or with a second `Host` header is refused, as is a batch of
more than 10 messages; a refused request ends its connection; `PUT`, `PATCH`, `HEAD` and `OPTIONS` get 405 like
`GET`; a client that sends nothing for 30 seconds is dropped; a tool call whose `arguments` are not an object is
"invalid params" (an empty list or `null` still means no arguments).

1. Only releases published **by the login in `[update] publisher`**, no drafts, no pre-releases, newer than the running version (no downgrades). Nothing the chat agent does can publish one. To be sure, restrict tag creation of `v*` to yourself in a GitHub ruleset.
2. Both archives are unpacked next to the old version (`~/releases/<version>+u<library>`, plain files only, no links or `..`). The library's and Bachman's tests run in a bubblewrap sandbox that cannot see the home of the service user, so the stored credentials are out of reach until the tests passed. The new updater must still find the releases (probe), and the new code must read your real config (`bachman config-check`).
3. `~/current` points to the new version in one step, the service restarts and must report the new version and stay up for 15 seconds.
4. If that fails the symlink goes back and the old version is started again. The result is kept for `bachman_update_check`. Three versions are kept.

An installation from before 0.12.0 gets the library once by hand: see "First installation" in the library's README.

Merging a pull request never changes the running installation; only a release you publish and an update you ask for do.

This closes a loop with Son of Anton: ask it for a missing tool, review and merge its draft pull request, publish a release, and tell the chat agent to update Bachman. Your review is the gate. The code that runs next to the credentials is whatever you merged and released.

## Tests

```
python3 -m unittest discover -s tests
```

Two shared packages must sit next to `bachman/` (both in `.gitignore`, an installation puts them there): agent-tool-base, which the code imports, and agent-tool-selfupdate, which the update adapter's tests need. Fetch the versions `selfupdate.toml` names with:

```
d=$(mktemp -d) && curl -fsSL https://github.com/ChristianNorbertBraun/agent-tool-selfupdate/archive/refs/tags/v1.1.0.tar.gz | tar xz -C "$d" --strip-components=1
PYTHONPATH="$d" python3 -m agent_tool_selfupdate fetch --publisher ChristianNorbertBraun --into .
```

The tests use a fake HTTP module and fake releases. They cover the hash extraction, the query format, that cookies only go to the login host, that mutations are refused without a request, the refresh after a stale hash, the login back-off, the tool output, the HTTP guards, the Google sign-in and document parsing, the YouTube and Spotify rules and the two-step confirmation, the connectors and per-client access, the release announcement, and the update tools (the update itself is tested in agent-tool-selfupdate). They run on every pull request, on `main` and on release tags.

## Status

- Done: connectors (Trello: read and write cards; Discord: start a thread), a discussion thread when an episode is out, read access to Spotify (drafts, transcript), reading the planning document in Google Docs and adding a new episode to it, scheduling a private video on YouTube and a draft on Spotify, self-update.
- Open: scheduling on Spotify was only tried with an audio draft, not with a video episode.

## License

MIT, see [LICENSE](LICENSE).
