# UI plan: one common language

Status: proposal, nothing here is built yet. Measured on 2026-12-26, after the new document editor was added.

The editor introduced a way of working that the rest of homebase does not follow yet. This plan names that language, applies it everywhere, and says in which order.

## What is inconsistent today

| Finding | Where |
| --- | --- |
| Three ways to edit: in place, a full form, a pencil in the list | record page, `/edit`, list |
| Two ways to filter: labelled dropdowns on lists, chips on live tables | list page, documents |
| A linked record looks different in five places: blue link, underlined link, badge, chip, browser-default blue | list, start page, record, editor, document cards |
| Ten fixed font sizes from 11 to 34 px, plus relative ones | `style.css`, `editor.css` |
| Eight different corner radii next to the `--radius` token | same |
| 21 inline `style` attributes in 7 templates | `entity_detail.html` has the most |
| Text at 11 px, and small click targets: 13 controls lower than 24 px on the service list | lists, forms |
| Weak contrast on the page background (4.5:1 is the usual minimum for text): placeholder grey 1.9:1, yellow 2.9:1, green 3.2:1 | tokens |
| Dark mode exists only in the handbook | everywhere else |
| Different words for the same thing: "Create", "New", "Add"; "Deleted!" with no way back, next to "Host saved · Undo" | all pages |

## The language

### Principles

1. **The page is the editor.** What you see is what you change. A form is only for creating something with required fields.
2. **One way for each thing.** One picker, one filter bar, one link chip, one message with Undo.
3. **Say what is true.** "—" means nobody answered. Automatic values show a lock. Old data shows its age.
4. **Never lose work.** Undo comes before "Are you sure?". A question is only for what cannot be undone.
5. **Two readers.** The owner gets speed and the keyboard. Readers of the handbook get large text, plain words and paper. They share words and symbols, not density.

### Words

| Use | For | Instead of |
| --- | --- | --- |
| **New** *service* | Making a record or document | Create, Add |
| **Link** | Connecting two things | Add relation, Create new Link |
| **Remove** | Undoing a link or filter; the thing itself stays | Delete, × without a label |
| **Delete** | The thing is gone | Remove |
| **record** | Any entry of the inventory | item, entity, entry |
| **live table** | A table filled from the inventory | query, block |
| **Filled in automatically** | Values from a collector | managed, synced |

Messages say what happened, without an exclamation mark: "Host saved", "jellyfin deleted". Errors say what to do next.

### Tokens

| Kind | Values |
| --- | --- |
| Text size | 12 (hint), 13 (app), 15 (reading), 18, 22, 34 (titles) |
| Space | 4, 8, 12, 16, 24, 40 |
| Corners | 4 (chip), 6 (control), 12 (dialog) |
| Colour by meaning | `--text`, `--text-dim`, `--line`, `--surface`, `--accent`, `--good`, `--warn`, `--bad`, each with a light and a dark value |
| Entity colours | the twelve `--rainbow-*`, only for icons of record types |

Nothing in a template or component uses a raw colour or pixel size. Text has at least 4.5:1 contrast, and controls are at least 24 px high, 44 px on touch screens.

### Components

One Jinja macro file and one CSS section each, and the same class names in `app.js`:

| Component | Exists as | Replaces |
| --- | --- | --- |
| **Link chip**: icon, colour, current name | `.link-chip` | badges and four kinds of links |
| **Picker** | `pick()` | dropdowns, multi-select lists |
| **Filter bar** | bar above live tables | dropdowns on list pages |
| **Property row**: label left, value right, click to edit | `<hb-field>` | detail grid with labels above |
| **Data table** | three versions | list, related records, live table |
| **Message with Undo** | `showToast(text, undo)` | "Deleted!", most `confirm()` dialogs |
| **Page head**: breadcrumb, title, `…` menu | document page | button rows with a red Delete |
| **Notice**: note, tip, warning | boxes in documents | home and list banners |
| **Empty state**: what this is, one action | five versions | |

## Page by page

- **Lists.** Click a cell to edit it, as in a spreadsheet. The filter bar works like the one above live tables, and a filtered list can be put into a document with "Copy as live table". The pencil column goes.
- **Record.** Properties as compact rows at the top. Below them the record's own notes in the document editor, then the documents that mention it. The Documentation tab goes.
- **New record.** Ask for the name only, then open the record page. Other required fields stay in a short dialog.
- **Start page.** "Needs attention" becomes a list you can work through: describing a service or adding a renewal date happens right there.
- **Documents.** A list with the first line and the linked records, instead of cards.
- **Search.** The search field opens the Ctrl+K palette with results as you type. One search instead of two.
- **Handbook.** Same words, chips as plain links, same notice symbols. Still no JavaScript.
- **Phone.** The side bar becomes a bar at the bottom; `/` and the block menu get a button above the keyboard.

## Order

Each step can be released on its own. Sizes are relative to the new editor (L).

| Step | Content | Size | Done when |
| --- | --- | --- | --- |
| 1. Foundation | Tokens, dark mode, contrast, word list applied, no inline styles | M | A test finds no raw colours, no other font sizes and no `style=` in templates |
| 2. Components | Macros for chip, table, page head, empty state, message | M | Every page uses them; the old CSS is deleted |
| 3. Records | Property rows, notes, name-only creation, delete with Undo | M | Describing a new service takes no page change |
| 4. Lists and search | Filter bar, cell editing, one search | M | Ten services can be given a status without leaving the list |
| 5. Start page and phone | Work-through list, bottom bar | S | Everything works at 390 px with a thumb |
| 6. Try it on people | One homelabber, one person who is not | S | See below |

Step 1 comes first because every later step would otherwise add more one-off styles.

Delete with Undo needs one addition on the server: a deleted record is kept for a while and can be restored with the same id, so links to it survive.

## How we know it is better

Watch people instead of counting features. Without help:

1. The owner documents a new service, with a live table and a link, in under two minutes.
2. The owner finds and corrects an IP address in under ten seconds.
3. Someone without technical knowledge finds out what to do when the internet is down, in the handbook and on paper, in under a minute.

Write down where they hesitate; that is the next plan.

## Not part of this

A theme builder, drag-and-drop dashboards, a separate mobile app, and a front-end framework. The components above are Jinja macros, CSS and plain ES modules, as today.

## Open decisions

- **Look:** keep the current calm, dense style (assumed here), or something with more character of its own?
- **Pictures:** upload is missing in the editor and matters for the handbook. It is a storage and backup question, so it is in the [roadmap](../ROADMAP.md), but could be moved before step 3.
