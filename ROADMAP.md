# Roadmap

homebase should answer two questions: "how did I set this up?" for the owner, and "what is this, and what do I do now?" for everyone else when the owner cannot be asked. The second one sets the priorities: the answer has to be findable, readable without technical knowledge, and available when the server is off.

## Known bugs

Reproduced on 2026-12-26 against a temporary database.

- **The PyPI package does not contain the app.** `homebase-server` 0.1.0 only prints "Hello from homebase!". The next release is 0.2.0 ([Releasing](docs/releasing.md)); remove this entry after it.

## Open

- **The handbook template is English only.** So are the interface and the headings of the print page.
- **The collector covers only Docker.** Everything else is documented by hand.
- **The interface has not been tried on people.** Watch a homelabber and someone who is not: document a new service with a live table and a link (under 2 minutes), correct an IP address (under 10 seconds), find in the handbook and on paper what to do when the internet is down (under 1 minute).
- **Photos cannot be added in the new-record form.** Only on the record's page afterwards.
- **A reader can open every record and document** in the read-only handbook view when they know its address, not only those the handbook links to.
- **Unused photos are never deleted.**

## Later

- **Calendar feed (`.ics`)** of renewal and warranty dates.
- **History.** Keep old versions of single records and documents. Checkpoints only go back with the whole database, and [assessments](docs/schema.md#assessments) keep answers over time only for questions you ask on purpose. Committing a text export to git may be enough.
- **Question wording kept with each assessment**, so that rewording a question does not change old ones.
- **"Assessed by" and sign-off** for assessments.
- **Drafts of long questionnaires**, saved before they are finished.
- **A report for auditors** from the assessments.
- **Translations** of the interface and the handbook template.
- **More sources for the collector:** Proxmox, then a network scan whose results the owner confirms.

## Not planned

- **Storing passwords.** Password managers do it better and have emergency access. homebase should say where to look.
- **Monitoring.** Link to Uptime Kuma or similar.
- **Moving to SQL now.** TinyDB is enough for a few hundred records. It still writes the whole file for every change. Reconsider when history or several simultaneous editors arrive.
