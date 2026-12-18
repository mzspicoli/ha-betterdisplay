"""Constants for the BetterDisplay integration."""

DOMAIN = "betterdisplay"
DEFAULT_PORT = 55777
CONF_TOKEN = "token"
UPDATE_INTERVAL_SECONDS = 10
# A reconnected display takes a few seconds to answer, so it's checked often until it does.
RECONNECT_CHECK_SECONDS = 1
RECONNECT_CHECKS = 15
# Input list probes per connection before concluding a display has no DDC capabilities.
INPUT_PROBE_ATTEMPTS = 6

CONF_DISPLAYS = "displays"
# Displays left out during setup, until they have been recorded as ignored.
CONF_EXCLUDED = "excluded"
CONF_NEW_DISPLAYS = "new_displays"
NEW_DISPLAYS_ADD = "add"
NEW_DISPLAYS_ASK = "ask"
# Applies once the displays present at first setup have been added.
DEFAULT_NEW_DISPLAYS = NEW_DISPLAYS_ASK
