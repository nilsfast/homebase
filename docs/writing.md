# Writing documents

A document page is always editable. Click and type; it saves by itself. The text is Markdown, but you never have to see the marks: they appear only next to the cursor.

## The keys worth knowing

| Key | What it does |
| --- | --- |
| `/` | Insert something: heading, to-do, box, table, code, live table |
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

## Boxes

```
> [!warning] Do not unplug the router
> The phone stops working.
```

The kinds are `note`, `tip`, `important`, `warning` and `caution`. Boxes and to-dos also appear in the family handbook and its PDF.

## If something goes wrong

- **No connection:** your text stays in the browser and is sent when the server is back, also after a restart of the browser.
- **Changed in two places:** the page asks which version to keep. Nothing is overwritten silently.
- **Pictures** cannot be stored yet. `![text](https://…)` shows one from the web, but not in the PDF.
