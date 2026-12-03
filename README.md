# Daily Picks Bot

A personal Discord bot. Every evening it DMs you the next day's NBA and NFL games with a button per team. Every morning it reminds you about unpicked games. Once games finish, it grades your picks and keeps a running record.

Serverless on AWS always-free (2 Lambdas, DynamoDB provisioned 1/1, EventBridge Scheduler, Function URL, SSM). Target cost: $0/month.

## Layout

```
src/core/        fixtures (ESPN), store (DynamoDB), grading, stats, slate, config, models
src/messaging/   Messenger protocol, Discord adapter (client, cards, render, interactions, badges), console adapter (dry run)
src/handlers/    Lambda entry points: scheduled.py (04:00/18:00), interactions.py (Discord POSTs)
scripts/         register_commands.py, dry_run.py, make_badges.py, backfill_v2.py, spike_v2_card.py
tests/           pytest; tests/fixtures/ holds saved ESPN responses
template.yaml    AWS SAM stack
```

To add Telegram later, create `src/messaging/telegram/` with a class that implements `messaging/base.py:Messenger` and wire it in `handlers/scheduled.py:build_messenger`.

## Local development

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q

# Run a pass against live ESPN data and print the messages. No AWS, no Discord.
.venv/bin/python scripts/dry_run.py --run both
```

`dry_run.py --send` sends real DMs (needs the `DISCORD_*` env vars). With the default in-memory store the button clicks will say "Couldn't find that game", because the deployed Lambda can't see your local data. To get working buttons, add `--table picks-bot`.

## Deploy

Prereqs: `brew install awscli aws-sam-cli`, then `aws configure`. Pick a region and use it throughout. The example uses `ap-southeast-2`.

### 1. Discord application

1. Go to https://discord.com/developers/applications, click **New Application**, then **Bot** and **Reset Token**. Copy the **bot token**.
2. Under **General Information**, copy the **Application ID** and **Public Key**.
3. Create a private server. Go to **OAuth2 → URL Generator**, tick the scopes `bot` and `applications.commands`, open the URL, and invite the bot to that server.
4. In the server's privacy settings, make sure **Direct Messages** from server members is on.
5. In Discord settings, go to **Advanced** and turn on **Developer Mode**. Right-click yourself and choose **Copy User ID**.

### 2. Secrets (SSM, standard tier, SecureString)

```sh
R=ap-southeast-2
for kv in DISCORD_BOT_TOKEN=xxx DISCORD_PUBLIC_KEY=xxx DISCORD_APP_ID=xxx DISCORD_USER_ID=xxx; do
  aws ssm put-parameter --region $R --type SecureString --overwrite \
    --name "/picks-bot/${kv%%=*}" --value "${kv#*=}"
done
```

### 3. Stack

```sh
sam build            # add --use-container if PyNaCl wheels give you trouble
sam deploy --guided  # stack name e.g. picks-bot; set BudgetEmail to get the $1 alert
```

The `InteractionsEndpointUrl` output is your Function URL.

### 4. Hook up Discord

1. Paste `InteractionsEndpointUrl` into **General Information → Interactions Endpoint URL** and save. Discord sends a signed PING, and the Lambda answers it.
2. Register the slash commands. This reads the token and app ID from SSM, or from env vars:
   ```sh
   AWS_REGION=ap-southeast-2 .venv/bin/python scripts/register_commands.py
   ```

### 5. Try it without waiting for 18:00

```sh
aws lambda invoke --region $R --function-name <ScheduledFunctionName> \
  --cli-binary-format raw-in-base64-out --payload '{"run":"evening"}' /dev/stdout
```

To see what would be sent without sending it, deploy with `DryRun=true`. The rendered messages are logged and no message IDs or recap flags are saved.

## Picking (v3 cards)

Each league's slate is a card with team badges. Every game has a dropdown and a **Note** button:

```
🏀 NBA · Tue 1 Dec
2 of 6 picked
─────────────────────────────
WSH @ CHA · 11:00am       [📝 Note]
[ WSH by 4–6              ▾ ]
```

- **Dropdown**: pick the winner and a margin range in one go (`DEN by 1–3` … `DEN by 11+`, the same for the other team), or `Not sure, lean X`, or `No idea, skip`. Two taps a game, no typing.
- **Ranges**: NBA in points, `1–3 / 4–6 / 7–10 / 11+`. NFL in scores, where a score is up to 8 points (touchdown + 2-point conversion): `a field goal (1–3) / 1 score (4–8) / 2 scores (9–16) / 3+ scores (17+)`. A range is stored as one number (NBA `2 / 5 / 8.5 / 13`, NFL `2 / 6 / 12.5 / 21`), so the margin stats work as before. Both tables are in `src/core/parse.py`.
- **NFL stats** use the same idea: `/stats` shows how often you were within a field goal, 1 score and 2 scores, and "close" NFL picks are one-score picks (8 or less). In Note you can type an NFL margin as `1 score`, `two possessions` or `a field goal`.
- **Note**: optional details: an exact margin (overrides the range, needs a team picked), total points, and why. Clear the exact margin to go back to its range.
- **Changing your mind**: pick again from the dropdown any time before tip-off. Only the team and margin change; your note and total are kept.
- **Locking**: the dropdown and Note are disabled once a game starts.
- **04:00 reminder** and **`/today`** use the same cards. Picking there also updates the original slate card.
- **Recap and commands**: the 18:00 recap is unchanged. `/stats` adds *range hit*: how often the real margin landed in the range you picked (exact margins via Note aren't counted). `/history` is unchanged.

Slates sent before the upgrade (the v2 three-button rows) keep working.

### NBA injuries

NBA cards have a **🩹 Injuries** button in the header, and there's an `/injuries` command for the current slate. Either one fetches ESPN's injury list at that moment and replies with both teams' injuries for every NBA game that day: who's out, game-time calls, day-to-day, and the body part. Nothing is fetched unless you ask. NFL is left out because its lists are too long for a DM.

### Team badges

`scripts/make_badges.py` draws a coloured circle per team (colours in `src/core/teams.py`) and uploads them as application emoji on the bot. The ids are committed in `src/messaging/discord/badges.json`. Teams without a badge show as plain text. Re-run with `--replace` after changing colours, then redeploy. `--preview DIR` writes the PNGs without uploading.

### Upgrading a v2 deployment

```sh
sam build && sam deploy        # code only; no infra changes, no backfill
AWS_REGION=ap-southeast-2 .venv/bin/python scripts/register_commands.py   # adds /injuries
```

### Upgrading a v1 deployment

```sh
sam build && sam deploy                                   # code only; no infra changes
AWS_REGION=ap-southeast-2 .venv/bin/python scripts/register_commands.py   # adds /history + options
AWS_REGION=ap-southeast-2 .venv/bin/python scripts/backfill_v2.py         # dry run: shows what changes
AWS_REGION=ap-southeast-2 .venv/bin/python scripts/backfill_v2.py --apply
```

v1 picks (no margin or confidence) count as confident picks, and the margin stats skip them.

## Behaviour notes

- **Schedule**: `EveningHour/Minute` (default 18:00) and `MorningHour/Minute` (default 04:00) are stack parameters. They're evaluated in `Australia/Sydney` by EventBridge Scheduler, which handles DST.
- **Locking**: a pick is saved only if the game is still `scheduled` and `start_time > now`. That check is a DynamoDB condition, so the record stays honest even if two clicks race.
- **Start-time changes**: games are also indexed by `league#event_id` (the `by_gid` GSI). When ESPN moves a game, its item moves to the new sort key with the pick intact.
- **Recaps**: each graded game is reported once, in the next evening recap, even if the 04:00 run graded it. No recap is sent when none of the graded games had a pick.
- **Fixture failures**: per-league fetch or parse errors trigger a "⚠️ fixtures fetch failed" DM. The run continues with whatever data it got.
- **ESPN quirk**: ESPN returns 403 to User-Agents containing "bot", so the fixtures client uses httpx's default User-Agent.
- **Capacity**: DynamoDB is 1 RCU/1 WCU on the table plus 1/1 on the index. That's well inside the 25/25 always-free allowance. `/stats` reads every graded game. That's fine for years at this volume, and you can raise `TableReadCapacity` (still free up to 25) if it ever throttles.

## Test fixtures

`nba_day.json`, `nba_scheduled.json`, `nfl_sunday.json` (includes the HOU 26-23 BAL overtime game) and `nfl_monday.json` are real ESPN responses captured on 30 Nov 2026. `nfl_postponed.json` and `nfl_tie.json` are derived from `nfl_sunday.json`, with the status and score edited, because neither case happened that week.
