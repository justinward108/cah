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

## Setting Up

### 1. Discord Application
1. Go to https://discord.com/developers/applications → **New Application** → name it **Cards Against Discord**.
2. **Bot** tab → **Reset Token** → copy the token (`DISCORD_TOKEN`). No privileged intents are required.
3. **OAuth2 → URL Generator** → select scopes `bot` and `applications.commands`, and permissions `View Channels`, `Send Messages`, `Embed Links`. Invite the bot to your server.

### 2. Linode / Ubuntu Server (systemd service)

Clone this repository on your Linux server and run the one-time installer:

```bash
git clone https://github.com/justinward108/cards-against-discord.git
cd cards-against-discord
sudo bash deploy/install.sh
sudo nano /opt/cah/app/.env          # paste DISCORD_TOKEN (and optional DEV_GUILD_ID)
sudo systemctl start cah
sudo journalctl -u cah -f            # watch live logs
```

`deploy/install.sh` creates:
- Dedicated system user `cah` (`--system --shell /usr/sbin/nologin`)
- Isolated virtualenv at `/opt/cah/venv`
- App code at `/opt/cah/app` and persistent SQLite database at `/opt/cah/data/cah_bot.db`
- Hardened systemd unit `/etc/systemd/system/cah.service` enabled for automatic startup on boot (`Restart=on-failure`, `ProtectSystem=strict`, `ReadWritePaths=/opt/cah/data`)

### 3. Deploy Updates & Manage the Service

```bash
# Deploy latest changes (backs up DB, syncs code, updates deps, restarts service)
cd ~/cards-against-discord
git pull && sudo bash deploy/update.sh

# Quick restart + status
sudo bash deploy/restart.sh
# or directly with systemd:
sudo systemctl restart cah
sudo systemctl status cah
sudo journalctl -u cah -f
```

### 4. Local Development & Testing

```bash
python3 -m venv .venv
source .venv/bin/activate   # or .venv\Scripts\Activate.ps1 on Windows
pip install -r requirements-dev.txt
cp .env.example .env
python -m cards_against_discord
pytest
```
