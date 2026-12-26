# Roadmap

homebase should answer two questions: "how did I set this up?" for the owner, and "what is this, and what do I do now?" for relatives when the owner cannot be asked. The second one sets the priorities: the answer has to be findable, readable without technical knowledge, and available when the server is off.

## Known bugs

Reproduced on 2026-12-26 against a temporary database.

- **A relation accepts anything.** `homebase service create x --host abc` or an id that does not exist is stored. It shows as plain text or "(deleted)".
- **The PyPI package does not contain the app.** `homebase-server` 0.1.0 only prints "Hello from homebase!". The next release needs a higher version number than 0.1.0, or pip keeps installing the placeholder.

## Open

- **No login.** Anyone who can reach homebase can change it. A reverse proxy or a private network is the workaround, and the command line cannot log in to a proxy.
- **The handbook template is English only.** So are the interface and the headings of the print page.
- **The collector covers only Docker.** Everything else is documented by hand.
- **The interface has no common language yet.** The editor works differently from lists, forms and search. The [UI plan](docs/ui-plan.md) describes one and the order of the work.

## Later

- **Review reminders.** A "last checked" date for documents and a live block listing the overdue ones. Outdated instructions are the main risk of the whole idea.
- **Impact view.** Follow `depends_on` and host links to answer "what breaks if this is off?"
- **Attachments.** Photos of the rack, labels and the fuse box, pasted or dropped into a document. For relatives, often worth more than text.
- **Calendar feed (`.ics`)** of renewal and warranty dates.
- **History.** Keep old versions of records and documents. Committing a text export to git may be enough.
- **Read-only access** for relatives, separate from the owner's login. Until then, use a reverse proxy.
- **Translations** of the interface and the handbook template.
- **More sources for the collector:** Proxmox, then a network scan whose results the owner confirms.

## Not planned

- **Storing passwords.** Password managers do it better and have emergency access. homebase should say where to look.
- **Monitoring.** Link to Uptime Kuma or similar.
- **Moving to SQL now.** TinyDB is enough for a few hundred records. It reads the whole file for every lookup: a handbook with 300 services and 50 sections takes about 4 seconds to open. Reconsider when history or several simultaneous editors arrive.
- **The `modules/grc` placeholder.** It is empty; delete it unless there is a concrete plan.
