# Daily Picks Bot: Design Brief 3 (Game Cards)

Status: built (Dec 2026). Builds on v1 (`DESIGN.md`) and v2 (margins, notes, unsure picks). Grading, stats and storage stay as they are. This brief changes **how picks are entered**: each game becomes a card with one dropdown, so a pick takes 2 taps and no typing.

Chosen from the mocks: option **B · Game cards**, with 4 margin ranges and team colour badges.

---

## 1. Goals

- **Faster**: pick winner + margin in one dropdown (2 taps a game, no typing). Today it's a form with typing for every game.
- **Nicer looking**: one card per league with team badges, kick-off times and pick status, instead of a text list above rows of buttons.
- **Detail stays optional**: exact margin, total and the reason live behind a **Note** button on each game.

### Non-goals

- A web page outside Discord (option C)
- Odds or ROI
- Changing grading rules, stats or the results recap text

---

## 2. Slate message layout (Discord Components V2)

Messages are sent with the `IS_COMPONENTS_V2` flag (`1 << 15`). With that flag a message has no `content`. Everything is a component.

```
Container  (accent: NBA #E8713C, NFL #3BA55C)
├─ Text Display   **NBA · Tue 1 Dec**  ·  2 of 7 picked
├─ Separator
├─ Section
│   ├─ Text Display   <WSH> WSH @ <CHA> CHA · 11:00am
│   └─ accessory: Button "Note"            custom_id note:{league}:{event_id}
├─ Action Row
│   └─ String Select                        custom_id pickselect:{league}:{event_id}
├─ Separator
├─ … next game …
```

`<WSH>` is the team's badge emoji (section 6).

### Component budget

A V2 message allows 40 components in total, nested ones included.

| Part | Components |
|---|---|
| Container + header text + separator | 3 |
| Per game: section, text, Note button, action row, select, separator | 6 |

So **6 games per message** (3 + 6×6 = 39). That's up from 5 today. Chunking works as in v1, with NBA and NFL still in separate messages.

### Card states

The game's text line changes with its state. The select and Note button are disabled once the game starts.

| State | Text line | Select shows |
|---|---|---|
| Not picked | `<WSH> WSH @ <CHA> CHA · 11:00am` | placeholder "Pick winner + margin" |
| Picked (range) | same | `✓ WSH by 4–6` (option marked `default`) |
| Picked (exact via Note) | `… · 11:00am · WSH by 6` | `✓ WSH by 4–6` (the range containing 6) |
| Unsure | same | `🤷 leaning LAL` / `🤷 no idea` |
| Started | `… · 🔴 live` / `… · final 104-112` | disabled, current pick shown |
| Postponed | `… · postponed` | disabled |

The header's "x of y picked" updates on every edit.

---

## 3. The dropdown

One String Select per game, max 25 options. We use 11:

| Option label | value | Emoji |
|---|---|---|
| DEN by 1–3 … DEN by 11+ (4 options) | `t:DEN:1` … `t:DEN:4` | DEN badge |
| DET by 1–3 … DET by 11+ (4 options) | `t:DET:1` … `t:DET:4` | DET badge |
| Not sure, lean DEN | `u:DEN` | 🤷 |
| Not sure, lean DET | `u:DET` | 🤷 |
| No idea, skip | `u:-` | 🤷 |

The away team comes first, matching "DEN @ DET".

### Ranges

Each range is stored as its middle value so margin stats keep working. The range label is kept as the raw text.

| League | Range 1 | Range 2 | Range 3 | Range 4 |
|---|---|---|---|---|
| NBA | 1–3 → 2 | 4–6 → 5 | 7–10 → 8.5 | 11+ → 13 |
| NFL | a field goal, 1–3 → 2 | 1 score, 4–8 → 6 | 2 scores, 9–16 → 12.5 | 3+ scores, 17+ → 21 |

NFL ranges count scores (changed after launch): a score is up to 8 points, a touchdown plus a 2-point conversion, with the field-goal game split out. The dropdown shows the name and the points ("1 score (4–8)"); only the points label is stored. The open-ended values (13 and 21) are a typical margin, not a true middle. Both tables are config in `core/parse.py`.

### What a selection saves

- `t:TEAM:n` → confident pick on TEAM, `pick_margin` = range midpoint, `pick_margin_text` = "4–6".
- `u:TEAM` → unsure with a lean on TEAM, no margin.
- `u:-` → unsure, no lean.

**Changed rule vs v2:** the dropdown replaces only the team, confidence and margin. **The note and total are kept**, so changing your mind doesn't wipe what you wrote via Note. (In v2 every submission replaced everything.)

Reply: `type 7` (UPDATE_MESSAGE) with the whole card re-rendered, V2 flag included.

---

## 4. Note button → details form

Opens a modal (`notemodal:{league}:{event_id}`), titled `DEN @ DET · details`.

| Field | custom_id | Required | Prefill |
|---|---|---|---|
| Exact margin | `margin_text` | No | saved exact margin, else blank |
| Total points | `total_text` | No | saved total |
| Why? | `note_text` (paragraph) | No | saved note |

On submit:
- **Exact margin** overrides the range midpoint (`pick_margin` = exact, `pick_margin_text` = what was typed). It needs a team, so with no pick or a no-lean unsure pick the margin is ignored and the reply notes it: "pick a team first to set a margin, saved the rest".
- **Total and note** are saved whether or not there's a pick. A note with no pick doesn't count as an entry, so the 04:00 reminder still fires.
- The v2 parser and its notes (margin unreadable, total out of range) apply unchanged.
- Reply `type 7` with the card re-rendered. If there's a note to show, edit the message over REST and reply with the ephemeral note instead (as v2 does).

---

## 5. Other messages

| Message | v3 |
|---|---|
| 04:00 reminder | Same card layout, only the unpicked games, header `⏰ 3 still unpicked` |
| `/today` | Same card layout for the current slate (first 6 open games get dropdowns, the rest are listed as text) |
| 18:00 results | Unchanged v2 text (badges can come later) |
| `/stats`, `/history` | Unchanged |

Picking from a reminder or `/today` still syncs the original slate card (v1 behaviour).

---

## 6. Team badges

- `scripts/make_badges.py` (dev only, uses Pillow):
  1. Draws a 128×128 PNG per team: a filled circle in the team's colour with the abbreviation in white.
  2. Uploads each one as an **application emoji** (`POST /applications/{app_id}/emojis`), named e.g. `nba_bos`.
  3. Writes `src/core/badges.json` (`{"NBA": {"BOS": "<emoji id>"}, …}`), which is committed and bundled with the Lambda.
- That's 62 emoji (30 NBA + 32 NFL), well under the 2,000 limit. The script is idempotent and reuses an existing emoji with the same name.
- Colours are approximate team colours in `core/teams.py`. They are generic circles, not logos.
- If a team has no badge, the plain abbreviation is used.

---

## 7. Interactions

| Interaction | custom_id | Handling |
|---|---|---|
| Select (type 3, component_type 3) | `pickselect:{league}:{event_id}` | lock check → save → type 7 |
| Button (type 3) | `note:{league}:{event_id}` | lock check → open details modal (type 9) |
| Modal submit (type 5) | `notemodal:{league}:{event_id}` | lock check → save details → type 7 |
| v2 buttons + modals | `pick:` / `unsure:` / `pickmodal:` / `unsuremodal:` | kept, so slates already sent before the deploy still work |

Started or postponed → ephemeral "🔒 locked, game already started", as now.

---

## 8. Stats addition

**Range hit %**, per league: the share of range picks where the actual margin landed inside the chosen range. It's added to `/stats` under margins. Picks with an exact margin (via Note) are excluded from it, but still count toward MAE and the within-X shares as in v2.

---

## 9. Edge cases

| Case | Handling |
|---|---|
| Dropdown open when the game starts, choice made after | Lock re-check on save, ephemeral locked note, card re-rendered disabled on the next edit |
| More than 6 games in a league | Chunked, 6 per message |
| Exact margin outside the chosen range | Exact wins. The select shows the range containing it, and the text line shows the exact value |
| Note on a game with no pick | Note and total saved, margin ignored with a note, reminder still fires |
| v1/v2 picks with no range | Select shows the range containing `pick_margin`, or just the team if there's no margin |
| Badge upload partially fails | The script reports which teams are missing. Those render without a badge |

---

## 10. Files

```
src/core/
  parse.py          # CHANGED: RANGES config, range_for(margin), midpoint lookup
  teams.py          # CHANGED: team colours
  badges.json       # NEW: generated emoji ids
  stats.py          # CHANGED: range hit %
src/messaging/discord/
  cards.py          # NEW: V2 card builder (container, sections, selects, budget-aware chunking)
  render.py         # CHANGED: slate/reminder/today use cards.py
  interactions.py   # CHANGED: select values, note modal ids
src/handlers/
  interactions.py   # CHANGED: pickselect / note / notemodal routes
scripts/
  make_badges.py    # NEW
tests/
  test_cards.py, test_ranges.py, test_interactions_v3.py
```

No infra changes. The template stays as it is.

---

## 11. Build order (one commit each)

1. **Spike**: send one hand-built V2 card to the DM with a working select. This confirms the flag, layout and type 7 update on mobile and desktop before anything else depends on it.
2. Range config + `range_for()` + tests.
3. `cards.py` V2 builder + component-budget chunking + tests.
4. Select + Note + details modal handling + tests (old v2 ids kept).
5. Reminder and `/today` on cards.
6. Badges: colours, `make_badges.py`, `badges.json`, rendering with fallback.
7. Range hit % in `/stats`.
8. README + deploy notes.

---

## 12. Not decided yet (for review)

- Container accent colours (NBA orange, NFL green above), or one colour for both.
- Whether the results recap should also move into a card with badges (currently out of scope).
- The 11+ / 17+ values (13 / 21). Worth revisiting once there's a few weeks of data on actual margins.
