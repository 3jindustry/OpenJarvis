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

## Ask and control

`jarvis home suggest` asks your configured model for improvements. Agents can use
`home_status` to read, and `home_control` to change a light, switch, fan or
thermostat. `home_control` always needs your confirmation.
