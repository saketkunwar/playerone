# Adding a domain

A **profile** tells the notebook what a kind of project is made of: what you change, what you measure, how you say each, and which changes should move which measurements. It is a JSON file with no code in it.

Built-in profiles (`electronics`, `woodworking`, `generic`) are read-only. Yours live in `data/profiles/` (or the folder in `NOTEBOOK_PROFILES_DIR`).

## The quick way

```bash
python app.py profile new baking                 # writes data/profiles/baking.json
python app.py profile test baking "set the setting to 180, result is 5"
```

`profile new` writes a small profile that already works. Open the file, rename the variables, change the patterns, and test again. `profile test` shows which rule matched, what each span cites, and what the engine concluded. Nothing is saved when you test.

In a browser: `/admin/profiles`, then "Start a new domain". The editor has the test panel beside it.

Check a file any time with `python app.py profile validate <file>`. It lists every problem at once.

## What is in a profile

| Field | What it does |
|---|---|
| `id`, `name`, `version`, `description`, `notes` | Identity. The id is lowercase letters, digits and underscores, and must match the file name. `notes` are for you. |
| `variables` | What you change (`kind: parameter`, or `kind: choice` for a word) and measure (`kind: measurement`). Each has a `label`, `unit`, `unit_words` ("volts"), `unit_scales` (`{"k": 1000}`), `better` (`higher`, `lower` or `neutral`) and optional spoken sentences. |
| `change_rules` | How a change is said. A regular expression with `<<new>>` (the new number) and optionally `<<old>>` ("from 3 to 5"). `entity` names the thing that changed. |
| `measurement_rules` | How a reading is said. `<<value>>` is the number. `<<filler>>` allows words such as "now reads". |
| `fit_rules` | Optional. "When this goes up, that should go up." A run that moves the other way is flagged. |
| `ambiguity_phrases` | Extra vague comparisons to ask about ("feels nicer"). "better" and "improved" are always covered. |
| `speech_fixes` | Words your phone mishears: `{"from": "register", "to": "resistor"}`. |
| `headline`, `glossary` | The sentences spoken back and the terms the notebook defines. |
| `metric` | The measurement "which change caused it?" looks at. |
| `number_units` | Extra words that make a spoken number a number ("two coats"). |
| `note_cues` | Optional. Extra cue phrases for sorting free notes, by category: `goal`, `question`, `problem`, `todo`, `idea`. They add to the built-in cues in `notebook/notes.py`. Example: `{"problem": ["tear out", "chip out"]}`. |

## Choices: a value that is a word

Some things you change are not numbers: the wood, the finish, the kind of joint. Declare them with `kind: "choice"` and the words the notebook may record:

```json
{"id": "finish_type", "label": "Finish", "kind": "choice",
 "allowed": ["oil", "wax", "shellac", "varnish"], "spoken_change": "Finish is {value}."}
```

A change rule for it uses `<<new_choice>>` (and `<<old_choice>>` for "from oil to wax"), which match one allowed word as a whole word, ignoring case:

```json
{"id": "finish_from", "variable": "finish_type", "entity": "finish",
 "pattern": "(?:switched|changed)\\s+the\\s+finish\\s+from\\s+<<old_choice>>\\s+to\\s+<<new_choice>>"}
```

Rules for a choice:

- It needs at least one `allowed` word (lower case letters and hyphens, at most 20 characters, at most 30 words). Only a choice has `allowed`.
- It has no unit, unit words, scales, `spoken` sentence or `better`. Its `spoken_change` uses `{value}` with no number format.
- A choice rule uses `<<new_choice>>`, never `<<new>>`. A number rule never uses a choice placeholder.
- A choice cannot be in a fit rule, which compares numbers.
- Everything else works as for a number: the engine pairs the old word with the earlier run's word, so "from sissoo to ash" when the handle was oak is a conflict.

The `joinery` profile (wood, joints, finish, sanding, drying, weight, balance, strike score) uses choices. A profile with no choice serializes and hashes exactly as it did before choices existed.

## Open fields

`"open_fields": true` lets the model (when `NOTEBOOK_LLM=on`) report a number you measured or described that the profile
does not list, such as "the head is 3 inches wide". It is stored as an ordinary **measurement** named from your own words
(`head_width`). It is accepted only if all of these hold: the quote is in what you said; the number is read again from the
quote and matches; the quote has no other number; the clause is something you state (not a doubt, a negation or a plan);
and every word of the name is in the quote, apart from generic words such as width, length, height or weight, with at least
one word from the quote. At most six per narration. It never creates a *change*, because two different components changed in
one run are flagged as a conflict. Off by default. Built-in `woodworking` and `generic` turn it on (version 2). A profile
that leaves it off serializes and hashes exactly as before.

## Notes: everything else you say

A profile only needs rules for numbers. Every clause that no change or measurement rule used is kept
as a note in the speaker's own words, so "I want to make an Indian club, the blank has a crack" is
recorded even though it has no number. Each note gets one category, from the first cue that
matches, checked in this order: goal, question, problem, to do, idea. A note with no cue is plain
"Noted". A clause that starts like a question ("why", "should I") is a question even without a
question mark, because speech recognizers often leave it out. Sorting is deterministic: it looks
for cue phrases and does not understand meaning. The latest goal is shown as the "Goal" tile on the
timeline, and every run's notes are in the "Notes" column.

A narration is refused only when it is empty, too long, or nothing but a run number and filler
words ("okay um").

### Placeholders

- `<<new>>` and `<<old>>` match a number, and a unit prefix such as the k in "4.7k" when the variable has `unit_scales`.
- `<<value>>` matches a measured number. `<<filler>>` matches words such as "is", "now" and "reads".
- A change rule can build the variable name from the sentence instead of declaring it: `"predicate_template": "{entity}_setting"` with a group `(?P<entity>...)`. The `generic` profile works this way, so it can record things it was never told about.

### Rules for patterns

Patterns are regular expressions, so they are checked when the profile loads:

- at most 300 characters,
- no nested quantifiers such as `(a+)+`,
- no repeated group of alternatives such as `(?:a|b)+`,
- they must compile, and contain the groups they need.

A profile that breaks a rule is refused with a message that says which.

## Saving and versions

Saving never changes runs already stored. Each profile has a version and a content hash. A saved edit raises the version, and each stored run records the hash of the profile it was made with, so you can always tell which rules produced it.

Runs are numbered separately for each profile.

## Using it

- Phone: pick the kind of project on the main screen.
- API: add `"profile": "baking"` to `POST /narrations`, or `?profile=baking` to the `GET` endpoints.
- Editing over the API needs the admin token: `PUT /profiles/{id}` with `Authorization: Bearer <token>`. `POST /profiles/test` tries a profile on a sentence.

## A worked example

`notebook/profiles/builtin/woodworking.json` is a complete one: grit, finish coats and drying time as parameters, smoothness, moisture and sanding time as measurements, a fit rule ("finer paper should be smoother"), and speech fixes. Its demo is `notebook/demos/woodworking.txt`, checked by `python app.py demo --profile woodworking`.

## Limits

Rules match words, so the notebook understands what a profile spells out. A sentence that says the same thing differently will not match until a rule or speech fix covers it. The `profile test` output and the "Refused" page in the audit UI show exactly what was heard and what matched, which is the way to find the missing pattern. A language-model classifier could help here later. See [engine-usage.md](engine-usage.md).
