# Terraforming Mars BGA Scraper

A comprehensive Python tool for scraping and analyzing Terraforming Mars game data from BoardGameArena. It comes as a desktop GUI application and as a headless script (`scrape_replays.py`) for unattended runs.

## 🚀 Quick Start

### Desktop GUI (Recommended for most users)

![Desktop GUI Screenshot](assets/scraper_screenshot.png)

#### **Windows Executable Download**
For Windows users who prefer not to install Python, you can download the latest pre-built executable from the [releases page](https://github.com/HStrand/bga-tm-scraper/releases/latest). Simply download the `.exe` file and run it directly - no installation required!

#### **Python Installation**
```bash
pip install -r requirements_gui.txt
python gui_main.py
```

### Headless script (macOS, Linux, servers, scheduled runs)
```bash
pip install -r requirements.txt
cp config.example.py config.py   # then fill in BGA_EMAIL, BGA_PASSWORD, API_KEY, CHROME_PATH
python scrape_replays.py -n 50
```
See [Headless Script](#headless-script-scrape_replayspy) for the details.

## 📋 Table of Contents

- [Overview](#overview)
- [Installation](#installation)
- [GUI Application](#gui-application)
- [Headless Script](#headless-script-scrape_replayspy)
- [Scraping One Player's Games](#scraping-one-players-games-scrape_player_replayspy)
- [Configuration](#configuration)
- [How It Works](#how-it-works)
- [File Organization](#file-organization)
- [Contributing](#contributing)

## Overview

### 🎯 What This Tool Does
- **Indexes Terraforming Mars games** from BoardGameArena table pages
- **Scrapes game logs** from BoardGameArena replay pages
- **Extracts comprehensive game information** including moves, resources, VP progression
- **Uploads everything to the central registry** behind [tfmstats.com](https://www.tfmstats.com)

### 🔧 Two Interfaces Available

#### **Desktop GUI** - User-friendly interface with:
- Visual progress tracking and statistics
- Assignment-based scraping system
- Built-in data download and analysis
- No command-line knowledge required

#### **Headless script** (`scrape_replays.py`) - the same replay scraping without a window:
- Requests an assignment, scrapes it and uploads the results in one run
- Runs on Windows, macOS and Linux
- Suited to cron, Task Scheduler and servers

## Installation

### System Requirements
- **Python 3.7+**
- **Google Chrome browser** (latest version recommended)
- **Windows/macOS/Linux** (tested on Windows 11)

### Quick Setup

1. **Clone the repository**
   ```bash
   git clone <repository-url>
   cd bga-tm-scraper
   ```

2. **Install dependencies**

   **For the GUI:**
   ```bash
   pip install -r requirements_gui.txt
   ```

   **For the headless script:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run it**

   **GUI** (settings are entered in the Settings tab):
   ```bash
   python gui_main.py
   ```

   **Headless script** (settings come from `config.py`, see [Headless Script](#headless-script-scrape_replayspy)):
   ```bash
   python scrape_replays.py
   ```

### Linux Setup

1. **Install Chromium and ChromeDriver**
   ```bash
   sudo apt install chromium-browser chromium-driver
   ```

2. **Set the correct ChromeDriver path in `config.py`**
   ```bash
   which chromedriver
   # /usr/bin/chromedriver
   ```
   Update `config.py` with the path returned above.

### Important Notes
- **Social Login Users (Google, Facebook, etc.)**: If you log in to BGA using a social login provider, you won't have a BGA-specific password. To create one, go to the BGA login page and click "Forgot password" to set a separate password for your account. This will not affect your ability to continue logging in with your social login provider.
- **ChromeDriver is installed automatically** on Windows/macOS - Linux users see [Linux Setup](#linux-setup) above
- **BGA Daily Replay Limit**: BoardGameArena limits replay access per day
- **API Key**: Required to receive assignments and upload results

## GUI Application

### 🖥️ Desktop Interface Features

The GUI provides a complete scraping solution with visual feedback and easy configuration.

#### **Main Features:**
- **🔧 Settings Management**: Configure BGA credentials, browser settings, and API keys
- **📋 Assignment System**: Get scraping tasks from the central registry
- **🚀 Progress Tracking**: Real-time progress bars and activity logs
- **📊 Statistics Dashboard**: View your contributions and community stats
- **💾 Data Download**: Export datasets in JSON or CSV format

#### **Getting Started with GUI:**

1. **Launch the application**
   ```bash
   python gui_main.py
   ```

2. **Configure settings** (Settings tab)
   - Enter your BGA email and password
   - Set API key (optional, for assignments)
   - Adjust scraping preferences

3. **Get an assignment** (Assignment tab)
   - Click "Get Assignment" to receive a scraping task
   - Choose between "Index Games" or "Collect Logs"
   - Review assignment details

4. **Start scraping** (Scraping tab)
   - Click "Start Scraping" to begin
   - Monitor progress in real-time
   - View detailed activity logs

5. **Check statistics** (Statistics tab)
   - See your contribution metrics
   - View community leaderboards
   - Track your progress over time

6. **Download data** (Download tab)
   - Export complete datasets
   - Choose JSON or CSV format
   - Monitor download progress

#### **Assignment Types:**

**Index Games**: Fast metadata collection
- Extracts ELO data on players and basic game info
- Scrapes game metadata like table configuration and map

**Collect Logs**: Detailed game analysis
- Downloads complete replay data
- Processes move-by-move game logs
- Extracts full game state information
- Provides rich data for analysis

### 📅 Scheduled Daily Scraping (Windows)

The Windows executable can scrape on its own every day, without the window open:

1. Enter your BGA credentials and API key in the Settings tab.
2. Open the **Scheduler** tab, tick **Enable daily scraping**, and set **Run at** (24-hour `HH:MM`, default `03:00`) and **Games** (up to 200).
3. Click **Save & Apply**. This creates the Windows scheduled task `BGA TM Scraper - Daily`.

The task starts at the chosen time and checks again every hour, so a run missed because the PC was off is caught up later. Each run continues an unfinished assignment or requests a new one, and runs after the day is done or the daily replay limit was hit are skipped. **Aggressive mode** retries every hour even after the limit was reached.

The task runs only while you are logged in to Windows. The Scheduler tab shows the task status and the history of past runs, **Run Now** starts a run immediately, and **View Log** opens `scheduler.log`. To stop, untick **Enable daily scraping** and click **Save & Apply**, which removes the task.

### 📱 GUI Screenshots and Workflow

The GUI is organized into tabs for different functions:
- **Settings**: One-time configuration
- **Assignment**: Get tasks from the registry
- **Scraping**: Execute tasks with progress tracking
- **Scheduler**: Daily unattended scraping (Windows)
- **Statistics**: View contributions and community data
- **Download**: Export data for analysis

## Headless Script (`scrape_replays.py`)

`scrape_replays.py` does what "Get Next Assignment" followed by "Start Scraping" does in the GUI, in one unattended run:

1. Requests a replay scraping assignment of up to N games from the registry.
2. Starts headless Chrome and logs in to BGA with your account.
3. For each game: opens the replay, parses it and uploads the game log and the replay page.
4. Stops when the assignment is done or BGA's daily replay limit is reached, and prints a summary.

### Setup

1. **Install Python 3 and Google Chrome**, then the dependencies (on macOS use `python3` / `pip3`):
   ```bash
   pip install -r requirements.txt
   ```

2. **Create `config.py`** in the repository root from the template:
   ```bash
   cp config.example.py config.py
   ```
   Copy the whole file; the scraper reads more of it than the values below. Then edit:

   | Setting | Value |
   |---|---|
   | `BGA_EMAIL`, `BGA_PASSWORD` | Your BGA login. With a social login (Google, Facebook, ...), set a BGA password first via "Forgot password". The email is also the name your scrapes are credited to. |
   | `API_KEY` | Your registry API key. |
   | `CHROME_PATH` | Path to the Chrome executable, or `None` to let Selenium find it. The template holds the Windows path; on macOS use `None` or `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"`. |
   | `CHROMEDRIVER_PATH` | Leave as `None`; ChromeDriver is downloaded automatically. |
   | `REQUEST_DELAY` | Seconds to wait between games. |

   Do not add `API_BASE_URL` unless you run your own registry; without it the script uses the production registry.

### Run

Run from the repository root:

```bash
# Request and scrape 200 games (the default and the maximum)
python scrape_replays.py

# Request and scrape 50 games
python scrape_replays.py -n 50
```

A working run starts like this and ends with a summary:

```
12:00:01 | INFO     | scrape_replays | Requesting new assignment for you@example.com (count=50)
12:00:03 | INFO     | scrape_replays | Received replay scraping assignment with 50 games
12:00:21 | INFO     | scrape_replays | [1/50] Processing game 670153426 (version 250604-1037) ...
12:00:40 | INFO     | scrape_replays |   Uploaded logs for game 670153426
...
Replay scraping summary
----------------------
Processed:  50
Successful: 50
Failed:     0
```

### Good to know

- **Daily limit**: BGA allows a limited number of replay views per account per day. The script stops at the first game BGA refuses. Request no more games than you have views left; the games you do not get to stay reserved for you for 24 hours before others can be given them.
- **No resume**: every run requests a new assignment. Unlike the GUI, the script does not continue an unfinished one.
- **Indexing assignments**: when the registry is low on games to scrape it hands out indexing work instead, and the script exits with `Assignment type 'indexing' not supported by this CLI`. Use the GUI for those, or try again later.
- **Scheduling**: the script needs no input, so it can run from cron or Task Scheduler, for example once a day:
  ```
  0 6 * * * cd /path/to/bga-tm-scraper && python3 scrape_replays.py -n 150 >> scrape_replays.log 2>&1
  ```

## Scraping One Player's Games (`scrape_player_replays.py`)

`scrape_player_replays.py` scrapes every Terraforming Mars game of one BGA player, for example your own. It uses the same `config.py` as the headless script (see [Setup](#setup)).

```bash
# Register and scrape all of the player's games
python scrape_player_replays.py 12345678

# Scrape at most 50 replays this run
python scrape_player_replays.py 12345678 --limit 50

# Only register the games; spends no replay views
python scrape_player_replays.py 12345678 --index-only
```

The player ID is the number in the address of the player's BGA profile page (`boardgamearena.com/player?id=12345678`).

One run reads the player's game history, registers the games the registry does not know yet, and then scrapes and uploads the replays, newest game first. When BGA's daily replay limit is reached it stops; run the same command again the next day and it continues where it left off, until it reports that nothing is left. Nothing is kept on your machine: the registry is the record of what is done, and games that are already stored are not scraped again.

## Configuration

### Headless script (`config.py`)

Copy `config.example.py` to `config.py` and set the values listed under [Setup](#setup). `config.py` holds your password and API key: keep it out of version control.

### GUI Configuration

The GUI keeps its own settings (credentials, API key, scraping preferences, current assignment), entered in the Settings tab. It does not read `config.py`.

### Speed Profiles

`SPEED_PROFILE` in `config.py` sets the scraper's page delays:

- **FAST**: Minimal delays, higher risk of rate limiting
- **NORMAL**: Balanced speed and reliability (recommended)
- **SLOW**: Conservative delays, maximum reliability
- **CUSTOM**: Define your own timing settings

## How It Works

### 🔄 Data Flow Overview

1. **Indexing**: games of top Arena players are registered in the central registry from their BGA table pages (players, ELO, map, expansions, date).
2. **Assignment**: a contributor's GUI or `scrape_replays.py` asks the registry for games that have not been scraped yet.
3. **Replay Scraping**: the replay page of each game is opened with the contributor's BGA account.
4. **Game Parsing**: the complete game log is extracted from the replay page.
5. **Upload**: the parsed game and the replay page are stored in the registry, which feeds [tfmstats.com](https://www.tfmstats.com).

### 📊 Data Extraction

**From Table Pages:**
- Player ELO data (Arena points, rank changes)
- Game settings (map, expansions, speed)
- Game metadata (date, duration, participants)

**From Replay Pages:**
- Complete move-by-move game logs
- Resource and production tracking
- VP progression throughout the game
- Card plays, tile placements, awards/milestones

## File Organization

```
bga-tm-scraper/
├── 📁 Entry points
│   ├── gui_main.py               # GUI
│   ├── scrape_replays.py         # Headless replay scraping
│   ├── config.example.py         # Template for config.py (headless script)
│   └── requirements*.txt         # Dependencies
│
├── 📁 Core Modules
│   └── bga_tm_scraper/
│       ├── scraper.py            # Web scraping logic
│       ├── parser.py             # Game parsing logic
│       └── bga_session.py        # BGA login and session handling
│
└── 📁 GUI Application
    └── gui/
        ├── main_window.py        # Main GUI window
        ├── api_client.py         # Registry API client (also used by the script)
        ├── scraper_wrapper.py    # GUI-scraper bridge
        ├── components/
        │   └── config_manager.py # GUI settings
        └── tabs/                 # One file per tab
```

## Contributing

### Development Setup
```bash
# Clone repository
git clone <repository-url>
cd bga-tm-scraper

# Install development dependencies
pip install -r requirements.txt
pip install -r requirements_gui.txt

# Run tests
python -m pytest tests/  # If tests exist

# Check code style
flake8 bga_tm_scraper/
```

### Submitting Changes
1. Fork the repository
2. Create a feature branch
3. Make your changes with tests
4. Submit a pull request with description

## License

This project is for educational and research purposes. Please respect BoardGameArena's terms of service and use responsibly.

### Usage Guidelines
- **Rate Limiting**: Respect BGA's daily replay limits
- **Personal Use**: Intended for personal analysis and research
- **Data Sharing**: Be mindful of player privacy when sharing data
- **Server Load**: Use appropriate delays to avoid overloading BGA servers

Happy scraping! 🚀
