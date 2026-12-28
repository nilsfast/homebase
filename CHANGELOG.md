# Changelog

## [0.2.0](https://github.com/nilsfast/homebase/compare/v0.0.2...v0.2.0) (2026-12-28)


### ⚠ BREAKING CHANGES

* after the update, open homebase once and choose a password. Collectors, scheduled exports and other commands need a token from Settings, Tokens. Behind a proxy with its own login, HOMEBASE_LOGIN=off keeps things as they were.

### ci

* releases with release-please, publishing to PyPI and ghcr.io ([d65e55a](https://github.com/nilsfast/homebase/commit/d65e55abbd585b49ae8bd9f42caf968f3f538cfd))


### Features

* a Checks page, and a report of it on the start page ([64b7b2f](https://github.com/nilsfast/homebase/commit/64b7b2ffa881d8fe344c0e7baccf67c2a635a67a))
* a connections chart, successors, pinned documents and a theme switch ([87970a7](https://github.com/nilsfast/homebase/commit/87970a799826540fddf46f0df17613c98b8cf38e))
* a demo schema with made-up data ([2a8c3fe](https://github.com/nilsfast/homebase/commit/2a8c3fefb849845bc85aff2790e2019fb6c21862))
* a gap assessment and a map chart in the demo data ([32e252b](https://github.com/nilsfast/homebase/commit/32e252b8bf3b7752b1f42a44386d8a6b10534d40))
* a graph of all services and what depends on them ([eb093ce](https://github.com/nilsfast/homebase/commit/eb093ce7e3712948db6e485940af067f1a0796bd))
* a login with owner and reader passwords and tokens for the command line ([73d7152](https://github.com/nilsfast/homebase/commit/73d7152db41f2f131d845c542d490a4a86224124))
* a Recently deleted page with restore and delete for good ([41d7e6f](https://github.com/nilsfast/homebase/commit/41d7e6ff6eab4ece8123631d66f43efc36e435ae))
* a record page that reads and edits like a document ([07e55b6](https://github.com/nilsfast/homebase/commit/07e55b6166646ea9e7222de37861d6e0c626cf2e))
* a Settings page to edit the schema and restore checkpoints ([76061ec](https://github.com/nilsfast/homebase/commit/76061ec299f202aef617862107f6d5ccbe7208f8))
* a What changed timeline of syncs and notes, and lists sort choices in the order of the schema ([2eae49a](https://github.com/nilsfast/homebase/commit/2eae49ac36676381054a42a9f40c38f91f249120))
* add deps locally ([34d6ea6](https://github.com/nilsfast/homebase/commit/34d6ea649a1669bfb56e94132c902f5b40b7db5a))
* add polymorphic ability to relations ([64c2ef3](https://github.com/nilsfast/homebase/commit/64c2ef3788c94b3835597170a49202c7d396ca63))
* assessments, the same questions about a record again and again ([9cb2d00](https://github.com/nilsfast/homebase/commit/9cb2d00cb609f0b5dadac3c56537027fdd4f3a44))
* atomic storage, partial updates, safe Markdown and schema sections ([31c0455](https://github.com/nilsfast/homebase/commit/31c0455bd218617df2beb8d21e82ba75ba624a2e))
* basic CLI ([6cedb37](https://github.com/nilsfast/homebase/commit/6cedb373f0fe2a6ce5ea1029b4745571270bfa12))
* capabilities, what people use and what to do instead when it is down ([0fad391](https://github.com/nilsfast/homebase/commit/0fad3916fa33c1efe69a427f1085e4682f95ed64))
* checkpoints of the database and the schema ([e6a88a0](https://github.com/nilsfast/homebase/commit/e6a88a081cae410a4c5110581c68747ff2eff064))
* delete with Undo, one search in the palette, new-record dialog and editing any field in place ([55e9d64](https://github.com/nilsfast/homebase/commit/55e9d6428718b7afb2518cf0beb9f3ce1723b6d7))
* design tokens, dark mode, readable contrast and larger controls ([123daee](https://github.com/nilsfast/homebase/commit/123daee58f9d92b64fb775e8a379cb99ffbc6a39))
* Docker collector, Compose labels and new CLI ([a58c305](https://github.com/nilsfast/homebase/commit/a58c305d14f59130f3c39b423c96ef5401d5e3c2))
* document basics ([1b0088f](https://github.com/nilsfast/homebase/commit/1b0088f6cbc1dfc0d6892e117b502ab3a01dc67e))
* document content edit and delete functionality ([5ef346d](https://github.com/nilsfast/homebase/commit/5ef346df4841a4270173ed10df72c136a1ac303b))
* editor colours from the tokens, and agent notes on the shared parts ([3799898](https://github.com/nilsfast/homebase/commit/3799898061e05794e1a642e0d37ce0fd7e168981))
* family handbook, PDF export, live blocks, start page and working filters ([f9c7fe4](https://github.com/nilsfast/homebase/commit/f9c7fe4e4636e2d6f48571ae201e4a737778cfad))
* homebase asks for a password ([66d3beb](https://github.com/nilsfast/homebase/commit/66d3bebc919570ee1ff45316e9a7cccf0807b4bd))
* lifecycle chart, from a start date to an end date per record ([2cc7a46](https://github.com/nilsfast/homebase/commit/2cc7a465264de2914106f23128dd9a911b3b97a2))
* list what can still be restored and delete it for good ([b23497d](https://github.com/nilsfast/homebase/commit/b23497dada1560a1665a9ba6f6d5cf6539b2b31c))
* lists edited cell by cell with a filter bar and sorting, documents as a list, one search ([cef6d8e](https://github.com/nilsfast/homebase/commit/cef6d8ea55a578841c9034253ab792c7de44b7e2))
* live charts as a {{chart}} line, in documents and on the start page ([7402383](https://github.com/nilsfast/homebase/commit/7402383bd7fe356ca16f71ba1afd9b5b23c7c459))
* live-preview document editor, command palette and editing records in place ([ee31817](https://github.com/nilsfast/homebase/commit/ee31817dac3759c7f0072049bf58107f727348cb))
* MIT licence, third-party notices, package metadata, drop the empty modules package ([280e64c](https://github.com/nilsfast/homebase/commit/280e64cb0bfda0f37f32a371c791a76d5a311525))
* module file structure ([85507cb](https://github.com/nilsfast/homebase/commit/85507cbe951e2f174593dc7d94bc0cfcf2f06747))
* more styling updates ([6e793af](https://github.com/nilsfast/homebase/commit/6e793afda2691cae4429ad7042dbf5d96652a891))
* new example schema ([6548990](https://github.com/nilsfast/homebase/commit/654899032fb0a5975f6b19483691b4c646c59416))
* new schema as roadmap ([b8cc14a](https://github.com/nilsfast/homebase/commit/b8cc14a1438a035a8ed62c1feea3d6f3f9b3d108))
* one quiet side bar, a bottom bar on phones and calmer palette and messages ([eb3ea42](https://github.com/nilsfast/homebase/commit/eb3ea42157a357e165de7d0a649ae3bdedbcb7f7))
* one-line editing of a text field where a list asks for it, Enter keeps the focus ([5869e16](https://github.com/nilsfast/homebase/commit/5869e16eba7df7183b2043d7822a35fee5ee5caa))
* overhaul documents ([682cf16](https://github.com/nilsfast/homebase/commit/682cf1609367ffa980e1791681bf57fa6e7b0476))
* photos in documents and Markdown fields, also in print and PDF ([6e1919c](https://github.com/nilsfast/homebase/commit/6e1919c72bd31118014a27f5e88b67d86df3915c))
* quiet settings on the start page, charts in the app's colours ([99928c7](https://github.com/nilsfast/homebase/commit/99928c74f7cd3716a6e83cc1cbca7c3cff645b60))
* redesign htmx rendering ([9e037e2](https://github.com/nilsfast/homebase/commit/9e037e2891845395fcdd29fd9d33f3a83b58ddc1))
* restore deleted records, search API, filters on every field and a short new-record form ([0dc06a1](https://github.com/nilsfast/homebase/commit/0dc06a1e75b8463a8d69297f54a1058372f70b22))
* revamp schema and tag system ([366bc0d](https://github.com/nilsfast/homebase/commit/366bc0d84bd5b10ea3dd69639b3228a0d46d9cc4))
* Settings with its navigation in the side bar and controls that are always visible ([a4b2546](https://github.com/nilsfast/homebase/commit/a4b2546314f6d46ed30d36b4894002191d6b57cc))
* Settings with two levels of navigation and rows that read like a record ([d8f70e4](https://github.com/nilsfast/homebase/commit/d8f70e48b85009bdebc1200b7f542f7392f6f71e))
* shared page components, one word list and no inline styles ([1d81303](https://github.com/nilsfast/homebase/commit/1d81303e25f90870b45a4674792f0311cafc07af))
* start page as a work list: describe, set dates and delete right there, welcoming first start ([f325f35](https://github.com/nilsfast/homebase/commit/f325f350b08f5e7102dbb316162ba581ebb20d51))
* tags can have values, are managed from the record menu, and assessments have none ([3988bc8](https://github.com/nilsfast/homebase/commit/3988bc821544659184ad8a87fe5c00e82ee09147))
* tests for chart lines, lifecycle charts and the start page API ([f863fdb](https://github.com/nilsfast/homebase/commit/f863fdbe89cabea34ff3724c77b7fa80ba6988a5))
* the demo's criticality tag has the values High, Medium and Low ([1fc8be1](https://github.com/nilsfast/homebase/commit/1fc8be148e09b4e857cb30aa67cb877ae4eb2d08))
* the map chart draws a box for each record with what it links to inside ([a0097a2](https://github.com/nilsfast/homebase/commit/a0097a25d373cc4ba31fcb3414c421bdf40e266f))
* the same small titles on every page ([ff12cee](https://github.com/nilsfast/homebase/commit/ff12cee23859bede9390da42fb317a67f2fad08b))
* update db API ([c4f2000](https://github.com/nilsfast/homebase/commit/c4f20003942b9f1d92c9c4c66a521c87c5a997e7))
* update entity display with icons for relations ([b7afd0b](https://github.com/nilsfast/homebase/commit/b7afd0b1374a7a6c6fd514a6e52de265d5277028))


### Bug fixes

* a connection type is shown on a record before it has any links ([8f13902](https://github.com/nilsfast/homebase/commit/8f13902f5dffe4adcb25dfb1f102a53ab242f7dd))
* a full disk does not stop logged-in reading; say what a reader can see ([8bb7f25](https://github.com/nilsfast/homebase/commit/8bb7f25888cbf2e83f35b7e6f21b46fc7ceec44c))
* a record restored after a sync created it again does not claim the same container twice ([cd72477](https://github.com/nilsfast/homebase/commit/cd7247754a980b1f1a448434355f5feb6a6966ab))
* centralize assets ([5f81b38](https://github.com/nilsfast/homebase/commit/5f81b38ce23c919d1b6313ca219d27230e9c8971))
* change a yes/no tag where it is shown, and no field name in the record template ([678525f](https://github.com/nilsfast/homebase/commit/678525f4139a02feec0f0f33d1275d18892e3802))
* chart rows with clear space and unbroken lines, a calmer colour order that stays with its value, and printed chart names have a page ([40aecc2](https://github.com/nilsfast/homebase/commit/40aecc268ad9f37e3ef4dbabf3d3123d04e01ec6))
* choose first col as display col instead of `name` ([a7d3385](https://github.com/nilsfast/homebase/commit/a7d3385f610c5378d336827edb527739a1018d31))
* clear messages for mistakes in the schema, and stored values that no longer fit ([f3a6102](https://github.com/nilsfast/homebase/commit/f3a61027320d46d80e9d5d57738246e48e2110a4))
* columns of printed tables keep room for a whole word ([23b4c9d](https://github.com/nilsfast/homebase/commit/23b4c9dd94307a384aa4eb4b0cf9ab29e232fbd9))
* connection titles, chip labels and a test for the record page ([1c05cd6](https://github.com/nilsfast/homebase/commit/1c05cd6f56cd9696a64f64d7a39fcddf5453d4df))
* delete endpoint ([85652e3](https://github.com/nilsfast/homebase/commit/85652e39ecd41313fdf799f219c99f83a343589e))
* docs styling ([4e7c290](https://github.com/nilsfast/homebase/commit/4e7c290d03ed73c34f600ee6e0658cfa924e1b88))
* document form inconsistencies ([a712162](https://github.com/nilsfast/homebase/commit/a712162a8a311c077cf3dd91da4ee1dae345519a))
* inventory docs page ([047545e](https://github.com/nilsfast/homebase/commit/047545e20fb74632299fdca0377cbb81888c313a))
* keep the space above the coverage section in Settings ([3ed1d8a](https://github.com/nilsfast/homebase/commit/3ed1d8a3a93617b79c56b1b545b202a947fa5777))
* lifecycle wording for what to notice, faded ended bars on paper and tick labels off the edges ([85ee1c8](https://github.com/nilsfast/homebase/commit/85ee1c8022fcd4a7fb7711b4e653df7a470816f3))
* list filter links keep the whole page, narrow cells stay readable while editing, search text without link addresses ([582e2af](https://github.com/nilsfast/homebase/commit/582e2af18b3de96df6bc63c40914543dcae2b52b))
* mobile layout ([03910f4](https://github.com/nilsfast/homebase/commit/03910f40ce50d4813c2c2737cd89979fca241eab))
* parse the database file only when it changed, and refuse links to records that do not exist ([ac9e62f](https://github.com/nilsfast/homebase/commit/ac9e62f47ca36bdb87fadcbfdc00d3494a9bc186))
* remove color from menu item text ([281ce3f](https://github.com/nilsfast/homebase/commit/281ce3f12d1180ad8f708f34fd055fb31688385b))
* serve creates schema.yaml from the packaged example on first start ([e770516](https://github.com/nilsfast/homebase/commit/e7705165c3af5bed815557296881fb7a50ed9e76))
* sticky live table headings, no block handle over text on phones, tests for the frame ([421ccd3](https://github.com/nilsfast/homebase/commit/421ccd39aedba6c6fc58540cb174c2e8c4671943))
* tag values on a line of their own, the demo's live table shows High ([b4ef9ad](https://github.com/nilsfast/homebase/commit/b4ef9ad490d96e9e9e04390b027e8e9d986aca43))
* tags in Settings open like fields, no Undo where it cannot work ([95be260](https://github.com/nilsfast/homebase/commit/95be2603aaaf57615b247eef4bc658c174424636))
* the smoke test no longer depends on what other tests created ([03a6588](https://github.com/nilsfast/homebase/commit/03a65882ca4c5276331e0791a1ebc72137ed2cfc))
* updates to filter styling ([f5b952a](https://github.com/nilsfast/homebase/commit/f5b952a3f27b75c881ca6ad38056003383943c51))


### Performance

* copy only what a read returns, parse YAML and Markdown once, compress responses ([218fcb3](https://github.com/nilsfast/homebase/commit/218fcb3879390ef472dc22fb55321ec7d5557456))
