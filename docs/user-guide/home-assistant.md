# Home Assistant

Jarvis can read a Home Assistant installation directly, tell you when someone
arrives or something goes wrong, and send a daily status. Detection uses fixed
rules, so alerts do not depend on the language model.

## Connect

```bash
jarvis home setup       # asks for the address and a long-lived access token
jarvis home status      # what needs attention now
```

If pasting the token does not work, copy it in Home Assistant and run
`jarvis home setup --clipboard` (Windows and macOS). Jarvis reads the token from the
clipboard, checks it, and then empties the clipboard.

The address and token are stored in `~/.openjarvis/credentials.toml`. A token has
the same rights as the Home Assistant user who created it, so prefer a dedicated
user.

## Configure alerts

In `~/.openjarvis/config.toml`:

```toml
[tools.home_assistant]
language = "en"                       # or "fr"
notify_service = "mobile_app_phone"   # notify.mobile_app_phone in Home Assistant
daily_report_time = "08:00"
offline_minutes = 15
watch = ["sensor.boiler_*"]           # also report these when offline
ignore = ["camera.old_*"]

[[tools.home_assistant.arrivals]]
sensor = "binary_sensor.driveway_person_detected"
label = "Driveway"
camera = "camera.driveway"
```

```bash
jarvis home test-alert  # one test notification
jarvis home watch       # keep running to receive alerts
```

`watch` reports alarms (smoke, gas, CO, water, tamper, problem), rooms below
`min_temperature`, offline cameras, thermostats, locks and covers, and low
batteries. Each problem is announced once, then again when it is solved. Alerts go
through Home Assistant, so none can be sent while it is down; Jarvis tells you
about the outage when it returns.

This does not replace certified smoke, CO or intrusion alarms.

## Run behind an icon on Windows

```powershell
uv sync --inexact --extra home-tray
uv run jarvis home tray --install
```

The icon near the clock replaces the window of `jarvis home watch`, and starts with
Windows: blue while watching, orange while Home Assistant cannot be reached, red when
the token or settings need attention. Right-click it for the status or to quit. Its
log is `~/.openjarvis/home_monitor.log`. Windows may hide new icons behind the `^`
arrow; drag Jarvis out to keep it visible.

## Run all the time on a small Linux computer

A mini PC without a screen is enough: watching needs no language model and no GPU.
On Ubuntu Server, signed in over SSH with your own user:

```bash
git clone <your OpenJarvis repository> ~/jarvis
~/jarvis/deploy/home-monitor/install.sh --config ~/config.toml --timezone America/Toronto
```

The installer asks for the access token, sends one test notification, then installs
the `jarvis-home` service. It starts with the computer and restarts after a crash.
Run the installer again after `git pull` to update; it keeps the token and settings.

```bash
systemctl status jarvis-home       # is it running?
journalctl -u jarvis-home -f       # what is it doing?
sudo systemctl disable --now jarvis-home
```

In the BIOS, turn on the option that starts the computer when power returns. Watch
from one computer only: two of them send every alert twice.

## Ask and control

`jarvis home chat` opens a conversation that can read and control the building. Add
`--voice` to speak and hear the answers, after installing the `speech` and `voice`
extras.

With those extras, the Windows icon also answers by voice, without a window: click it,
or choose "Listen for Jarvis" in its menu and say "Jarvis, is everything all right?".
The microphone then stays open until you turn it off in the same menu. Sound is
recognized in memory on this computer, never saved or sent. A change to a device
still needs a spoken or clicked yes. For French, in `config.toml`:

```toml
[speech]
language = "fr"
model = "parakeet"      # downloads 490 MB once; fast without a graphics card
wake_word_model = "parakeet"
device = "cpu"          # leaves the graphics card to the language model
compute_type = "int8"
voice_id = "ff_siwis"
```

If Jarvis misses its name, choose "Test my voice" in the menu: you read five sentences,
every microphone listens at once, and Jarvis keeps the best one. The sound is not saved.
"large-v3-turbo" is a little more accurate for questions, but can take several seconds.
To choose the microphone yourself, put part of its name in `microphone` under `[speech]`.

The language model stays loaded while the microphone is open, except during a
full-screen game. A loud television can still hide the name.

Jarvis asks once who is talking, then uses that name. After an answer that ends with a
question, it keeps listening, so there is no need to say "Jarvis" again. Describe the
tone you want in `default_system_prompt` under `[agent]`.

### Network and cameras

Jarvis reads what Home Assistant already shows, so it needs no other password. With the
UniFi integration, for example, it can say which access point is offline, and an access
point or switch that stays offline is also reported by the monitoring. List the
connectivity sensors that prove the internet works:

```toml
[tools.home_assistant]
internet = ["binary_sensor.8_8_8_8", "binary_sensor.1_1_1_1"]
```

Ask "is someone outside?" and Jarvis looks at one current picture from each camera, with
the local model, which must accept images. Pictures are held in memory, never saved or
sent, and people are not identified. A small model can miss something, above all at night:
do not rely on it for security.

### A code for changes

Everyone may ask questions; only the person with the code may change something:

```toml
[tools.home_assistant]
require_code = true
```

Then choose the code in the icon's menu ("Choose the code for changes"). Until a code is
chosen, every change is refused. Afterwards, each change opens a window that names the
device and waits one minute for the code. The code is typed, never spoken, and only a
salted hash is kept, in `~/.openjarvis/home_code.json`. Five wrong codes block changes
for 15 minutes. The program checks the code, not the language model. Without a screen,
changes are refused. Seeing and erasing the memory needs the code too.

The code covers Jarvis only: the Home Assistant app and wall switches still work, and
someone who can use your computer account can edit or delete these files. Lock your
session when you leave.

### Search the web

Off by default. To let Jarvis look up what it does not know, for free and without a key:

```toml
[tools.home_assistant]
web_search = true
place = "Québec, Canada"    # the town, for "near here"
```

Then ask "what restaurants are open near here?" or "look up...". Shops and restaurants
come from OpenStreetMap, which is asked for one kind of place around a rounded position;
hours are often missing there. Other questions go to You.com, or to DuckDuckGo when its
free limit is reached, with the town. Only the question is sent: no name, no memory, no
building status. The pages are read by the local model without any tool, so a page cannot
make Jarvis act. The weather comes from Home Assistant's own forecast.

### Stays and past temperatures

For a rented building, name the calendar with the rentals:

```toml
[tools.home_assistant]
stays_calendar = "calendar.rentals"
```

Jarvis then answers "Is anyone booked this weekend?" with the dates. The names, phone
numbers and notes of the calendar are never said, kept or given to the language model.

"Was it cold in unit 3 last night?" is answered from the history of Home Assistant,
without any setting.

### Memory

Off by default. To remember people and conversations between restarts:

```toml
[tools.home_assistant]
memory_days = 90        # 0 keeps nothing
```

Jarvis then keeps, in `~/.openjarvis/home_memory.json` on this computer: names people
give, what they ask it to remember ("remember that..."), sentences such as "my sister is
called Julie", and the text of each exchange. Conversations expire after `memory_days`.
Sound is never kept, nor what an unnamed person says, nor the building's old status.

A name is not proof of identity: anyone near the microphone can give any name and hear
what that person said. Do not tell Jarvis secrets. "What Jarvis remembers" in the icon's
menu shows and erases it; "forget me" and "forget everything" also work, with a yes.

### Let Claude answer (optional)

A small local model is limited in conversation. With your own Claude API key, Claude
can answer instead. Install the `inference-cloud` extra, copy the key, then run
`jarvis home online`: it reads the key from the clipboard, checks it, saves it on this
computer and empties the clipboard. `jarvis home online --off` forgets it.

While it is on, the text of the conversation and the building's status that it needs
(and the memory about the person talking) go to Anthropic, which bills the key's account. Sound and the wake word stay on this
computer, changes still need your yes, and the local model answers when Claude cannot
be reached. Choose the model with `online_model` under `[tools.home_assistant]`.

`jarvis home suggest` asks your configured model for improvements. Agents can use
`home_status` to read, and `home_control` to change a light, switch, fan or
thermostat. `home_control` always needs your confirmation, or your code.
