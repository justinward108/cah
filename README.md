# Cards Against Discord

A Discord bot for playing Cards Against Humanity inside Discord channels, packaged as a hardened Linux `systemd` service with one-command install, deploy/update, and restart scripts (matching `the-modfather` and `vision`).

Based on [DivinoAG/CardsAgainstDiscord](https://github.com/DivinoAG/CardsAgainstDiscord), rewritten for `discord.py` 2.x with working slash commands, private ephemeral hand selection (no DMs required), per-channel game isolation, bundled starter decks, and SQLite persistence.

---

## Commands

### Players
| Command | What it does |
|---|---|
| `/join` | Join the Cards Against Humanity lobby in this channel |
| `/leave` | Leave the game in this channel |
| `/hand` | View your current white cards privately |
| `/status` | Show current phase, Card Czar, and scores |
| `/stats [user]` | View round wins, game wins, and games played |
| `/leaderboard` | Top players across the bot |
| `/listpacks` | List available card packs and enabled status |
| `/cah-help` | Show command summary privately |

### Admins / Hosts (`Manage Server`)
| Command | What it does |
|---|---|
| `/start [points_to_win]` | Start a game in this channel |
| `/end` | End the current game (keeps players in lobby) |
| `/resetgame` | Reset the game and clear the lobby |
| `/settimer <seconds>` | Set delay between rounds (5–120 seconds) |
| `/addcards <pack> <black\|white> <text>` | Add a custom card to a pack |
| `/removecards <card_id>` | Remove a card by numeric ID |
| `/filterpacks <pack\|all> <enable>` | Enable or disable a card pack |
| `/listcards [pack] [type] [limit] [offset]` | Browse cards in the database |
| `/searchcards <term>` | Fuzzy search cards by text |

---

## Step-by-Step Setup Guide

### Step 1: Create the Discord Bot Application

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Name it **Cards Against Discord** (or whatever name you want) and click **Create**.
3. Open the **Bot** tab on the left:
   - Click **Reset Token** → **Yes, do it!** → copy the token and keep it safe. You will paste this into `DISCORD_TOKEN` on your server.
   - You do **not** need any Privileged Gateway Intents (no Message Content or Server Members intent required).
4. Open **OAuth2 → URL Generator**:
   - Under **Scopes**, check:
     - `bot`
     - `applications.commands`
   - Under **Bot Permissions**, check:
     - `View Channels`
     - `Send Messages`
     - `Embed Links`
   - Copy the generated URL at the bottom, open it in your browser, choose your Discord server, and authorize the bot.
5. *(Optional, for instant slash-command registration)*: In Discord, enable **User Settings → Advanced → Developer Mode**, right-click your server icon, and click **Copy Server ID**. You can paste this into `DEV_GUILD_ID` so slash commands appear immediately instead of waiting up to an hour for global sync.

---

### Step 2: Clone onto Your Linode Server

1. SSH into your Linode server.
2. **Always move to your home directory first** so you don't accidentally clone inside another bot's folder:
   ```bash
   cd ~
   pwd
   ```
   *(This puts you in `/home/<your-user>` — or `/root` if you are logged in as `root`. Keeping your source clones in `~/cards-against-discord`, `~/the-modfather`, etc. keeps them cleanly separated from the live runtime directories in `/opt/`.)*
3. Clone the repository:
   - If your server uses **SSH keys** for GitHub:
     ```bash
     git clone git@github.com:justinward108/cards-against-discord.git ~/cards-against-discord
     ```
   - Or over **HTTPS** (GitHub will prompt for your username and Personal Access Token if the repo is private):
     ```bash
     git clone https://github.com/justinward108/cards-against-discord.git ~/cards-against-discord
     ```
4. Enter the cloned folder:
   ```bash
   cd ~/cards-against-discord
   ```

---

### Step 3: Run the One-Time Installer

From `~/cards-against-discord`, run:

```bash
sudo bash deploy/install.sh
```

What `deploy/install.sh` does automatically:
- Installs `python3` and `python3-venv` if needed
- Creates a dedicated locked-down system user `cah` (`--system --shell /usr/sbin/nologin`)
- Creates `/opt/cah/app` (runtime code), `/opt/cah/data` (SQLite database), and `/opt/cah/venv` (Python virtual environment)
- Copies `.env.example` to `/opt/cah/app/.env` with `chmod 600` (only readable by `cah` / `root`)
- Installs `/etc/systemd/system/cah.service` and runs `systemctl enable cah` so the bot **starts automatically whenever the server reboots**

---

### Step 4: Configure `.env`

Open the live config file in `nano`:

```bash
sudo nano /opt/cah/app/.env
```

Replace `paste-bot-token-here` with your real Discord bot token:

```dotenv
DISCORD_TOKEN=your-real-discord-bot-token
DB_PATH=/opt/cah/data/cah_bot.db
DEV_GUILD_ID=
DEFAULT_HAND_SIZE=7
DEFAULT_TIMER_SECONDS=15
POINTS_TO_WIN=7
LOG_LEVEL=INFO
```

Save and exit `nano`:
1. Press **Ctrl + O**, then **Enter** to save.
2. Press **Ctrl + X** to exit.

---

### Step 5: Start the Service & Verify

Start the bot:

```bash
sudo systemctl start cah
```

Check that it is running (`active (running)`):

```bash
sudo systemctl status cah
```

Watch the live logs to confirm it logged in and synced slash commands:

```bash
sudo journalctl -u cah -f
```

Look for lines like:
```text
Synced 17 global slash commands
Logged in as Cards Against Discord#1234 (id=...)
```
Press **Ctrl + C** to stop watching the logs — the bot stays running in the background.

---

## Day-to-Day Operations (Deploy, Restart, Logs)

### Deploy a New Version from GitHub
```bash
cd ~/cards-against-discord
git pull
sudo bash deploy/update.sh
```
`deploy/update.sh` automatically backs up `/opt/cah/data/cah_bot.db`, copies the updated code into `/opt/cah/app`, updates Python packages in `/opt/cah/venv`, updates the systemd unit if changed, and restarts `cah`.

### Restart, Stop, Start, or Check Status
```bash
sudo bash ~/cards-against-discord/deploy/restart.sh   # restart + print status
sudo systemctl restart cah                            # restart directly
sudo systemctl stop cah                               # stop the bot
sudo systemctl start cah                              # start the bot
sudo systemctl status cah                             # check if running
```

### View Logs
```bash
sudo journalctl -u cah -f           # follow live logs (Ctrl+C to exit)
sudo journalctl -u cah -n 100       # last 100 log lines
```

### Troubleshooting
- **Bot immediately exits (`status=1/FAILURE`)**: Run `sudo journalctl -u cah -n 50` — most common cause is forgetting to replace `DISCORD_TOKEN=paste-bot-token-here` in `/opt/cah/app/.env`.
- **Slash commands don't show up in Discord right away**: Global slash commands can take up to an hour the first time. Set `DEV_GUILD_ID=<your-server-id>` in `/opt/cah/app/.env` and run `sudo systemctl restart cah` for instant sync.
- **Database backups**: Every `deploy/update.sh` run saves a timestamped backup in `/opt/cah/data/cah_bot.db.bak-YYYYMMDD-HHMMSS`.

---

## Local Development & Testing

```bash
python3 -m venv .venv
source .venv/bin/activate   # or .venv\Scripts\Activate.ps1 on Windows
pip install -r requirements-dev.txt
cp .env.example .env
python -m cards_against_discord
pytest
```
