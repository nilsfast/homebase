# Writing documents

A document page is always editable. Click and type; it saves by itself. The text is Markdown, but you never have to see the marks: they appear only next to the cursor.

## The keys worth knowing

| Key | What it does |
| --- | --- |
| `/` | Insert something: heading, to-do, box, table, code, live table, chart |
| `[[` or `@` | Link to a record or document by name, or create a record |
| `Ctrl+K` | Jump anywhere. With text selected: turn it into a link |
| `Ctrl+/` | Menu for the current block: turn into, move, duplicate, delete |
| `Ctrl+B`, `Ctrl+I`, `Ctrl+E` | Bold, italic, code |
| `Alt+↑`, `Alt+↓` | Move the block. The handle beside it can also be dragged |
| `Ctrl+Enter` | Tick or untick a to-do |

On a Mac, use ⌘ and ⌥. In a table, Tab goes to the next cell and adds a row at the end; Enter goes down. Pasting a web address onto selected text makes a link.

## Live tables and values

These show what is in the inventory when the document is opened or printed, so they are never out of date. Insert them with `/`, then change filters and columns with the buttons above the table. You can also type them, each on a line of its own:

```
{{table service status=active show:name,host}}
{{table services category="media server" only:filled}}
{{value host/1 ip}}
```

- `field=value` filters. Use quotes when the value has a space.
- `show:` chooses the columns, in this order.
- `only:filled` leaves out records with nothing in those columns.

A list page can write the line for you: choose its filters and columns, then **Copy as live table** and paste it into a document. (The button is missing while you search the list or show only what is not described yet, because a table cannot do that.)

Entity types and fields are the names in your `schema.yaml`. If a line cannot work, the page says why.

## Charts

A chart is one more live line: it is drawn from the inventory whenever the page is opened or printed. Insert it with `/` ("Chart of …" or "Lifecycle chart") and change it with the buttons above it, or type it:

```
{{chart service}}
{{chart service by:status as:donut}}
{{chart service by:host status=active sort:name limit:8 title:"Services per host"}}
{{chart service as:lifecycle}}
```

| `as:` | Shows |
| --- | --- |
| `bar`, `column` | One bar per group. `bar` is the usual one |
| `donut` | Shares of a whole |
| `number` | One large figure |
| `timeline` | Each record on a date, such as a renewal; today is marked |
| `lifecycle` | One bar per record from a start date to an end date |
| `map` | A box for each record with what it links to inside, such as what each capability depends on |

| Word | Meaning |
| --- | --- |
| `field=value` | Only these records, as in a live table |
| `by:` | The field to group by. Dates group by month, or `by:launch_date/year` |
| `sum:`, `avg:` | Add up or average a number field instead of counting records |
| `split:` | Divide each bar by a second field |
| `sort:` | `value` or `name`; on a lifecycle chart `from` (the usual one), `to` or `name`; a map puts the box with the most links first, or goes by `name` |
| `limit:` | How many groups, rows or boxes; the other groups become "Other" |
| `title:` | Your own heading, in quotes |
| `color:` | `blue`, `green`, `yellow`, `violet`, `pink`, `orange`, `aqua` or `red` |
| `size:` | `small`, `medium` or `large` |

Only the record type is required. Records without an answer are shown as "Not answered".

A **lifecycle chart** takes its dates from `from:` and `to:` (any two date fields) and its colour from `by:` (a choice such as a status). Without them it uses the launch date, retirement date and status of the schema's `lifecycle_status` section, or else the first and last date field. A dashed bar means nobody wrote down the start or the end. It also says when something has ended, ends soon, or ends before it starts.

### Connections

```
{{connections service/3}}
```

A record on the left and its connections to the right, by kind and with their number: "Depends On 2 Network Devices". Click a kind to list its records, and a record to see its own connections, and so on. The icon of a record opens its page; "Back" and "Forward" go through your steps. Insert it with `/` ("Connections chart"). The same diagram is on the page of every record that is linked to another. In the handbook and on paper the names are written beside each kind.

### On the start page

The start page has the same charts, tables and values. It begins with a few suggestions made from your schema and records. Point at one, or tab into it, to change it with the same buttons; the "…" button moves it, deletes it (with Undo) or lets you edit its line. On a touch screen that button holds everything. "Add graphic" adds one and can go back to the suggestions. The list is stored on the server, so everyone sees the same page.

## Boxes

```
> [!warning] Do not unplug the router
> The phone stops working.
```

The kinds are `note`, `tip`, `important`, `warning` and `caution`. Boxes and to-dos also appear in the handbook and its PDF.

## Photos

Paste a picture, drop it on the text, or type `/` and choose **Photo** (on a phone this also opens the camera). Then type the caption. This works in documents and in Markdown fields of records, when you edit them on the record's page.

The browser makes the picture at most 2000 pixels wide or high before it sends it, which also removes the place where it was taken and all other details stored in the file. JPEG, PNG, WebP and GIF; an animated GIF becomes a still picture.

Photos show in the handbook, on the print page and in the PDF, also when the server is off. A click opens the full size. In the text a photo is `![Caption](/files/….jpg)`; delete that line to remove it. The file itself stays on the server.

`![text](https://…)` shows a picture from the web, but not in the PDF.

## Keep a document at hand

The pin at the top of a document, or in its row on the Documents page, lists it in the side bar. On a phone it is under "More". Everyone sees the same pins.

## If something goes wrong

- **No connection:** your text stays in the browser and is sent when the server is back, also after a restart of the browser.
- **Changed in two places:** the page asks which version to keep. Nothing is overwritten silently.
