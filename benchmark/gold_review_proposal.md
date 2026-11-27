# Gold review: proposed changes (for the team, not applied)

The official benchmark's gold sheet `descriptor_updates_13052026` (282 sentences, the file
`goldstandard_testing_dataset.xlsx`) has rows that no prediction can match, or that the team
annotated two ways. This file lists them with a proposed change. **Nothing here is applied to
the gold**: the team decides each row, then edits the sheet and reruns the benchmark (scores of
before and after side by side, since every change moves the ceiling).

Rows are the sheet's rows, the header being row 1. Found by reading the rows that fail in every
run (SPOT-chat-api, package 3, October 2026) and by a scan of the whole sheet in November 2026:
entity names that appear twice in one row, names one or two letters away from a bundle
descriptor, "at least ... away", and "either ... or".

## 1. Two entities with the same name (the benchmark cannot score them)

| Row | Gold now | Proposal | Why |
|----:|----------|----------|-----|
| 63 | two entities `restaurant`, each with another `brand` | one `restaurant` with the two brands as alternatives, or `restaurant` and `restaurant 2` (see 4.) | The pairing matches entities by name, so the gold does not reach a perfect match against itself; the ceiling of the benchmark is 98.9%. |
| 202 | two entities `restaurant`, each with another `name` | `restaurant` and `restaurant 2`, or the scorer pairs same-name entities by their properties | As above. The scorer side is session 18b's fix (same-name and same-bundle entities stay apart). |
| 103 | `bank` and `money transfer`, both in one bundle | keep; note for the scorer | Two entities of one bundle are paired with each other's predictions; 18b keeps them apart. |

## 2. Typos kept in the gold's names

The gold corrects the user's typos in most rows (row 10 "restaurents", row 103 "mony transfer",
row 166 "health car center" are written correctly in the gold), but not in these. A prediction
that corrects the typo fails the name match, which compares letter by letter.

| Row | Gold now | Proposal |
|----:|----------|----------|
| 248 | `backery` | `bakery` |
| 253 | `baskeball court` | `basketball court` |

Spelling variants that are not typos (`centre`/`center`, `co-working`/`coworking`,
`communications mast`/`communication mast`, rows 114, 145, 166, 182, 212, 243) are left: the
tag search finds both. `diving school` (rows 206, 228) is not `driving school`.

## 3. Areas: typos fixed in some rows, kept in others

Areas are compared as text, so the gold should settle on one rule: the usual spelling of the
place (proposed), as rows 118 (Lombrady → Lombardy), 132 (Paraiba → Paraíba) and 84 do.

| Row | Gold now | Proposal |
|----:|----------|----------|
| 204 | `dubrovnic` | `Dubrovnik` |
| 108 | `Coruia, Maramures Country, Romania` | `Coruia, Maramureș County, Romania` |
| 84 | `ş` (cedilla) in `Costeştii din Vale` | `ș` (comma below), the Romanian spelling |
| 106 | `US` expanded to `United States` | keep; the same rule for every row (expand or keep) |
| 256 | the country dropped (`Petro-Slavyanka, Saint Petersburg`) | add the country the sentence names, or note why not |
| 26 | `Plovdiv (Province)` with the brackets | `Plovdiv Province` |

## 4. Readings the team annotated two ways

| Topic | Rows | Gold now | Proposal |
|-------|------|----------|----------|
| "Italian restaurant" | 10, 24, 43 vs 169, 173, 213 | one descriptor (`italian restaurant`) in the first three, `restaurant` + `cuisine` in the others | one rule: `restaurant` + `cuisine=…` (the e2e gold's reading). This is the whole cuisine score (49%): no model can satisfy both halves. |
| Brand names | 92 vs 200 | `brand:McDonald's` (the gold corrects the user) vs `brand:mcdonalds` (as the user wrote it) | one rule (the brand's own spelling, proposed), or the scorer compares names without punctuation and case |
| A brand as a plain object | 252 | `dm market` and `burger king` as objects, without `brand:` | `brand:dm` and `brand:Burger King`, as other rows write brands |

## 5. Rows against the decisions of package 1 (the chat reports them as limits)

| Row | Gold now | Chat's answer | Proposal |
|----:|----------|---------------|----------|
| 113 | "at least 50.5 metres away" as a distance relation of 50.5 m (a *maximum*) | limit `min_distance` | Decision: either the gold drops the row (or marks it as a limit), or SPOT gets a minimum distance. As it is, the gold rewards the opposite of the sentence. |
| 63 | "either A or B" as two required objects | limit `alternatives` | Decision: one object with alternatives (see 1.), or a limit. SPOT's one-shot path now reads "or" as one entity each (NLP, session 9). |

## 6. Single rows

| Row | Gold now | Proposal |
|----:|----------|----------|
| 200 | "near" as 100 m | 250 m, the prompt's table for "near" (or the table changes) |
| 10 | a cluster spacing of 50 m beside a relation of 100 m | elsewhere a cluster takes the relation's distance: one rule |
| 46 | the material value `concrete_block` (an OSM value) | the user's words (`concrete block`), as the other properties |

## 7. Which object a relation belongs to

Open to reading in rows 55, 61, 94, 95, 198, 253, 258 and 273; for 273, 274 and 279 the
annotators' own comments say so. Proposal: the relation goes to the object the sentence names
right before the distance, and a row whose sentence allows both readings gets a note (or is
reworded), since the scorer accepts only one.
