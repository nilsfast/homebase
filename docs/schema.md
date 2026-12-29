# Schema reference

`schema.yaml` defines what you can record. homebase builds the pages, forms, API and commands from it. You can edit it on the Settings page or by hand.

## Editing

| Where | What you can change | Takes effect |
| --- | --- | --- |
| Settings: each type under "Record types", "Tags", "General" | Types, fields, sections, assessments, tags, `strict_fields` | At once |
| Settings: "Checks", "Collector" | Coverage rules, review interval, the collector mapping | At once |
| Settings: "YAML" | The whole file | At once, when you save |
| The file itself, in your own editor | The whole file | After a restart |

- A checkpoint is made before every change saved on the Settings page, so you can go back. Edits by hand get none: make one with "New checkpoint" first. See [Checkpoints](deployment.md#checkpoints).
- After editing by hand, restart before you change anything on the Settings page. With Docker, the container may still have the old file, and a change saved in the browser is then lost.
- The forms change only the lines they have to, so your comments and formatting stay. A comment directly above an entry belongs to it: it moves up and down and disappears with it. Moving a field to another section removes its comments. A `schema.json` is rewritten with an indent of two spaces.
- Internal names are chosen when something is created and cannot be changed in the forms.
- Changing a field's type drops the options of the old type, such as `options`, `target` or `min`, and the `default`.
- Edit as text: `meta`, internal names, giving a type that lists `fields` directly some sections, and turning an existing type into a junction or back. The forms also refuse to change a part that uses anchors, aliases or `<<`, a `{ }` with comments inside, or a block that uses a name twice.
- If the file was changed since the page was loaded, nothing is saved: the page shows or offers the present file.
- If the file is read-only, the Settings page shows it but cannot change it. See [Changing the schema](deployment.md#changing-the-schema).

## Example

```yaml
tags:
  critical: { label: Critical }
  priority: { label: Priority, options: [High, Medium, Low] }

entities:
  host:
    label: Host
    icon: hard-drive
    information:
      additional_fields:
        location: { type: string, label: "Physical Location" }
    enabled_sections: [lifecycle_status]

  service:
    label: Service
    icon: server
    enabled_sections: [lifecycle_status, dependencies]
    sections:
      hosting:
        label: Hosting
        fields:
          url: { type: url, label: "URL" }
          host: { type: relation, target: host, related_name: "Hosted Services" }
```

## Top level

| Key | Meaning |
| --- | --- |
| `entities` | Required. The things you record, by internal name. |
| `tags` | Labels added to every entity type that uses sections, except assessments. Yes/no, or with `options` one of several values. Shown under the record's title once set, and set from "Tags…" in the record's … menu. |
| `globals.strict_fields` | `true` rejects fields the schema does not define. By default they are stored as they are. |
| `collector` | Where collected facts go, see [Collector](#collector). |
| `checks` | Settings of the Checks page, see [Checks](#checks). |
| `meta` | Free-form. Returned by the API, otherwise unused. |

## Entity types

| Key | Default | Meaning |
| --- | --- | --- |
| `label` | from the name | Singular name |
| `plural` | label + `s` | Plural name |
| `icon` | `box` | A [Lucide](https://lucide.dev/icons) icon name |
| `color_id` | assigned in order | Colour, 1 to 12. Any other value counts as not set. |
| `display_field` | first field | The field used as the record's title |
| `list_columns` | the title and up to four other fields that are not `hidden`: required ones first, then by name | Columns in the list and in live tables. The title is always included. |
| `information.additional_fields` | | Fields added to the Information section |
| `enabled_sections` | | Ready-made sections, see below |
| `sections` | | Your own sections, each with a `label` and `fields` |
| `junction` | | Marks a type that only connects two others, see below |
| `acts_as` | | `host` or `network`: puts the records on the [network graph](#network-graph) |
| `assessment` | | Marks a type whose records answer questions about another record, see [Assessments](#assessments) |

Every type that uses `information`, `enabled_sections` or `sections` starts with an Information section containing `name` (required) and `description`, and has the tags unless it is an assessment.

Older schemas can put `fields` directly under the entity type instead. Such a type gets no default fields, tags or sections.

Field names must be unique within an entity type, across all its sections. If two sections use the same name, the later one replaces the earlier one.

Some names are taken, and homebase refuses the schema if you use them: fields called `id`, `q`, `limit` or `offset` or starting with `_`; entity types called `document`, starting with `_`, or containing anything but letters, digits, `-` and `_`; tags called `name` or `description`. An entity type called `serve`, `schema`, `sync`, `export`, `note`, `timeline` or `password` gets no commands of its own.

### Ready-made sections

| Name | Fields |
| --- | --- |
| `lifecycle_status` | `status` (planned, active, deprecated, retired), `launch_date`, `retirement_date`, `successor`: the record of the same type that replaces this one |
| `dependencies` | `depends_on`: links to any number of records of any type |
| `handover` | Plain questions for the handbook: `purpose` ("What is this for?"), `if_off` ("What happens if it is switched off?"), `who_knows` ("Who else knows about it?"), `renewal_date` ("Renews on") |
| `outage` | `workaround` ("What to do instead") |
| `review` | `last_reviewed`: records of this type are listed for review, see [Checks](#checks) |

A successor is stored once, on the old record. The new record lists the old one under "Predecessors", where you can also choose it. One record can replace several. A record cannot be its own successor, directly or through others. If your schema already has a field called `successor`, yours is used and this logic is off.

The [graph page](architecture.md#graph) draws `depends_on` and the `host_field` of a collector, no other relations. Records in the last stage of `lifecycle_status` are marked as retired.

The handbook shows the `handover` and `outage` fields first.

### Capabilities

A capability is what people use, whatever it runs on: Photos, TV, Internet, Heating. Someone in the house knows that the photos are gone, not that Immich is down. It is an entity type like any other:

```yaml
entities:
  capability:
    label: Capability
    plural: Capabilities
    icon: layout-grid
    enabled_sections: [dependencies, outage]
```

- Link each one to the services it needs with "Depends On". The graph page then shows which capabilities stop when a host does.
- "What to do instead" is for whoever is there when it fails. A new handbook lists the answers under "What stops working if you do". In an existing handbook, add `{{table capability}}` where you want them.
- `{{chart capability as:map by:depends_on}}` draws a box for each capability, with what it depends on inside.

### Junctions

A junction connects two types and holds details about the connection, such as the port a host uses on a network. It is hidden from the sidebar and edited from the pages of the two records.

```yaml
entities:
  host_network:
    junction: { left: host, right: network }
    fields:
      host: { type: relation, target: host, required: true }
      network: { type: relation, target: network, required: true }
      ip: { type: string }
```

Name the relation fields after the entity types they point to. A record of those types has a section for the junction with a "Link" button, also before anything is linked; the button uses that name to fill in the form.

### Network graph

The graph page has a second view, "Network": hosts and networks are nodes, and a line joins each host to every network it is on. `acts_as` says which types take part. Several types can have the same role, such as computers and network devices.

```yaml
entities:
  host:
    acts_as: host
    information: {}
  network:
    acts_as: network
    information: {}
  host_network:
    junction: { left: host, right: network }
    fields:
      ip: { type: string, label: "IP Address" }
      host: { type: relation, target: host, required: true }
      network: { type: relation, target: network, required: true }
```

- The lines come from the junctions between a host type and a network type. The first filled field of the junction that is not a link, yes/no or long text stands on the line, so put the address first. Point at the line to see the others.
- A relation field from a host type to a network type, or the other way round, counts as well. One with target `"*"`, such as "Depends On", does not.
- Junctions and assessments cannot have `acts_as`. In Settings it is "Acts as", in the type's General section.

## Assessments

An assessment type records answers about another record at a point in time, such as a yearly risk review. Each record is one review of one thing on one date. The type's own fields are the questions.

```yaml
entities:
  service:
    label: Service
    enabled_sections: [lifecycle_status]

  risk_review:
    label: Risk Review
    assessment: { of: service, every: 180 }
    sections:
      exposure:
        label: Exposure
        fields:
          from_internet: { type: boolean, label: "Reachable from the internet?" }
          personal_data: { type: boolean, label: "Holds personal data?" }
      rating:
        label: Rating
        fields:
          risk: { type: enum, label: "Risk", options: [low, medium, high], required: true }
          actions: { type: markdown, label: "What has to be done?" }
```

| Key | Meaning |
| --- | --- |
| `of` | Required. The entity type that is assessed, or `"*"` for any type. Junctions and assessments cannot be assessed. |
| `every` | Optional. After how many days a new one is due, from 1 to 36500, without quotes. |

homebase adds two required fields: `subject`, the record it is about, and `assessed_on`, the date (today if left out). `name` is not required: left empty, it becomes "Risk Review: Jellyfin, 2026-12-27" and follows a changed subject or date. A name you write yourself stays.

- **New one:** the form is a page with all questions, by section. A yes/no question has a third answer, "Not answered". A question left unanswered there stays open, even if it has a `default`.
- **The subject's page** compares the last four side by side, newest first, and marks the answers that changed. Questions none of them answered are only counted. With `every`, it says when the next one is due. "Repeat with the last answers" fills in the form from the newest one.
- **Checks page:** with `every`, each assessment type lists what is due, with a button for a new one. With `of: service` that includes services never assessed. With `of: "*"` it covers only records assessed before. Planned and retired records are left out. More than another `every` days overdue is urgent.

Not allowed in an assessment type: `junction`, `fields` directly under the type (use `sections`), your own section called `assessment`, and fields called `subject` or `assessed_on`. Assessments have no tags.

**Rewording a question also changes the wording shown for old answers.** When the meaning changes, add a new field instead.

## Fields

`{ type: string }` and the short form `string` mean the same.

| Type | Value | Extra options |
| --- | --- | --- |
| `string` | Text | `min_length`, `max_length`, `pattern` (regular expression, matched from the start) |
| `markdown` | Long text with [Markdown](https://commonmark.org/help/) formatting and tables. Raw HTML is shown as text. | |
| `number` | Finite number | `min`, `max` |
| `boolean` | Yes or no | |
| `date` | `YYYY-MM-DD` | |
| `datetime` | `YYYY-MM-DDTHH:MM` | |
| `url` | Starts with `http://` or `https://` | |
| `email` | Email address | |
| `enum` | One of a list | `options`, all text. Put numbers and `yes`/`no`/`on`/`off` in quotes. |
| `tags` | List of words | |
| `relation` | Link to another record | `target`, `many`, `related_name` |
| `json` | Any JSON. Left out of the handbook. | |
| `list` | List of values. One per line in the web form. | `item_type` (default `string`) |

These work for every type:

| Option | Default | Meaning |
| --- | --- | --- |
| `label` | from the name | Name shown to people |
| `required` | `false` | Must be filled in when creating a record, unless there is a `default` |
| `default` | | Used when no value is given |
| `searchable` | `true` | `false` leaves a text field out of search |
| `hidden` | `false` | Leaves the field out of the automatically chosen `list_columns` |
| `display` | | `chips` makes a `boolean` or `enum` field a tag: shown under the title once set, not among the fields. It has no effect on other types. |

### Relations

- `target` is an entity type, or `"*"` for any type.
- `many: true` allows several links.
- `related_name` is the heading on the other record's page.
- A relation stores the record's id. A `"*"` relation stores `homebase://<type>/<id>`.

A relation also shows up on the record it points to. For a `"*"` relation, including `depends_on`, the heading appears only when something points there. Without `related_name` it reads like "Services: Depends On this".

In Markdown, `<homebase://host/1>` shows the record's current name as a link, and `[the server](homebase://host/1)` keeps your text.

## What is refused

A schema with one of these mistakes is not saved on the Settings page, and homebase does not start with it. The message says where the mistake is.

- A file that is not UTF-8 or not valid YAML, an alias that contains itself, or a value the API cannot send, such as `.nan`.
- No entity type, a type without fields, a name from the list above, or a list where names with their settings belong.
- An unknown field type or ready-made section.
- An `enum` without a list of text `options`; a `min`, `max`, `min_length` or `max_length` that is not a number; a broken `pattern`; a `default` that does not fit its field.
- A relation without a `target`, or with one that does not exist.
- A `display_field`, `list_columns`, `junction`, `collector` or `checks` entry that is incomplete or names something that does not exist.
- An `acts_as` other than `host` or `network`, or one in a junction or assessment.
- An `assessment` without `of`, of a type that cannot be assessed, with another `every` than described, or in a type with something [not allowed](#assessments) there.

The Settings page also refuses a file larger than 1 MB. Its forms refuse a field or tag name the type already uses, a new section with the name of a ready-made one or `assessment`, and a ready-made section that would replace a field of your own.

Some mistakes are not refused; the default is used instead:

- a `label`, `plural`, `icon` or `related_name` that is not text or a number
- a `color_id` that is not 1 to 12
- an `item_type` that is not a field type (text is used)
- a relation `default` that is not a link

`required`, `searchable` and `hidden` in quotes mean yes for `"true"`, `"yes"`, `"on"` and `"1"`, and no for any other text.

## Collector

`collector` says which records [`homebase sync docker`](collector.md) fills.

```yaml
collector:
  docker:
    entity: service
    host_field: host
    fields:
      name: name
      project: project
      image: image
      ports: ports
      state: state
    documentation: [description, purpose, if_off]
```

| Key | Meaning |
| --- | --- |
| `entity` | Required. The entity type that gets one record per service. |
| `fields` | Which fact goes into which field. Docker sends `name`, `project` (the Compose project, which tells apart services with the same name), `image`, `ports` (a list) and `state`. Facts you leave out are ignored. |
| `host_field` | A relation with a fixed target and without `many`. It is set to the record whose title is the reporting host's name. |
| `documentation` | A collected record is "undocumented" while all these fields are empty. Default: `description`, if the type has it. |

An unknown entity type or field is [refused](#what-is-refused). A new record needs all `required` fields; if the collector cannot fill one, the record is not created and the run reports it.

### Labels

A container label `homebase.<field>` fills that field of its record. The value is text:

| Field type | Write |
| --- | --- |
| `boolean` | `true` or `false` |
| `number`, `json` | as in JSON |
| `tags`, `list`, `many` relation | `a, b` or a JSON list |
| relation | the other record's id or title; for `"*"`, `homebase://host/1` or a title. A title must match exactly one record. |

[Who owns a field](collector.md#who-owns-a-field) explains what happens when a label and a person both fill in a field.

## Checks

The Checks page lists what is out of date, missing or contradictory, and the start page shows the same as a report. Most checks need no settings; they appear when the schema has what they look at.

| Check | Finds | Needs |
| --- | --- | --- |
| Dates | Dates that are past or less than 60 days away | date fields in `handover` |
| Missing | Collected records the last sync did not find | a collector |
| Descriptions | Collected records whose `documentation` fields are all empty. The first of them is written right there, as one line; give a text field first place | a collector |
| Lifecycle | Something in use that depends on something deprecated or retired; a retirement date that is near or past; something deprecated without a successor | `lifecycle_status` |
| One per type, such as Capabilities | Records without dependencies or without "What to do instead", or that depend on something missing, deprecated or retired | `outage` |
| Backups, or any other link | Records that nothing links to | `coverage`, below |
| Reviews | Documents, and records of types with the `review` section, that nobody has reviewed for a year | |
| One per assessment type | Records that are due for a new one | [`assessment`](#assessments) with `every` |
| Syncs | Hosts that went silent, and warnings | a collector |
| PDF copy | No export of the handbook in 35 days | |

Planned and retired records are left out of Lifecycle, `outage`, `coverage` and Reviews. Past dates, missing records, silent hosts, dependencies on something retired or missing, and assessments more than a whole interval overdue are marked as urgent.

"Renew" next to a date offers today, or the stored date plus a month, a quarter, half a year or a year.

```yaml
checks:
  review_days: 365            # the default
  coverage:
    - label: Backups
      entity: service         # these records …
      linked_by: backup.covers  # … should be linked from this field
      where: { criticality: true }  # optional: only these
```

`coverage` looks at direct links only: a backup that covers a host does not count for the services on it.

## Changing a schema that has data

homebase does not migrate records, and no change to the schema deletes anything. Before you save, and after a change in a form, the Settings page says how many records are affected.

| Change | What happens to stored values |
| --- | --- |
| Remove a field or a type | Its values or records are no longer shown. Adding the same name again brings them back. |
| Change a label | Nothing |
| Rename an internal name (in the YAML text only) | The values are hidden under the old name, and so are the records of a renamed type. The old name brings them back. |
| Change a field's type | Values that do not fit stay stored and are shown as text |

Documents that use an old name show a notice in its place. When you rename an internal name in the text, also rename it where `target`, `list_columns`, `display_field`, `collector` and `checks` use it. To move the values along, make a checkpoint, stop the server and rename the keys in `data/db.json`.
