"""Constants for the BetterDisplay integration."""

DOMAIN = "betterdisplay"
DEFAULT_PORT = 55777
CONF_TOKEN = "token"
UPDATE_INTERVAL_SECONDS = 10
# Input list probes per connection before concluding a display has no DDC capabilities.
INPUT_PROBE_ATTEMPTS = 6

CONF_DISPLAYS = "displays"
CONF_NEW_DISPLAYS = "new_displays"
NEW_DISPLAYS_ADD = "add"
NEW_DISPLAYS_ASK = "ask"
# Applies once the displays present at first setup have been added.
DEFAULT_NEW_DISPLAYS = NEW_DISPLAYS_ASK
