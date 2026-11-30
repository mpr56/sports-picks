# Daily Picks Bot

A personal Discord bot. Every evening it DMs you the next day's NBA and NFL games with a button per team. Every morning it reminds you about unpicked games. Once games finish, it grades your picks and keeps a running record.

Serverless on AWS always-free (2 Lambdas, DynamoDB provisioned 1/1, EventBridge Scheduler, Function URL, SSM). Target cost: $0/month.

## Layout

```
src/core/        fixtures (ESPN), store (DynamoDB), grading, stats, slate, config, models
src/messaging/   Messenger protocol, Discord adapter (client/render/interactions), console adapter (dry run)
src/handlers/    Lambda entry points: scheduled.py (04:00/18:00), interactions.py (Discord POSTs)
scripts/         register_commands.py, dry_run.py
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

## Picking (v2)

Each game has three buttons: `[ away ] [ home ] [ 🤷 unsure ]`.

- **Team button**: opens a form. *How close?* is required (free text like "by 6", "5-8", "by five", "tight one, like 3"). *Total points* and *Why?* are optional.
- **🤷 unsure**: opens a form where every field is optional. *Leaning?* accepts an abbreviation, city, nickname or common short name (e.g. `BOS`, `Boston`, `Celtics`, `Cs`). If you leave it blank, the pick is skipped and isn't graded.
- **Changing your mind**: tap any button before tip-off to reopen its form, prefilled with what you saved. The new submission replaces the old one, including switching between confident and unsure.
- **Recap**: unsure picks never count toward the main record. Leans are tracked on their own line.
- **Commands**: `/stats [league] [period]` shows accuracy (margin error, bias, close vs blowout, totals, with vs without a reason). `/history [n] [filter]` shows recent picks with your notes, and `filter:misses` is the one for reviewing bad reasoning.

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
