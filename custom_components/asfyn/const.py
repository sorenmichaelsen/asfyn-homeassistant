"""Constants for the asfyn.dk district heating integration."""

from datetime import timedelta

DOMAIN = "asfyn"

CONF_REFRESH_TOKEN = "refresh_token"
CONF_CUSTOMER_ID = "customer_id"
CONF_ESTATE = "estate"
CONF_METER = "meter"
CONF_INSTALLATION = "installation"
CONF_CLIENT_SECRET = "client_secret"
CONF_LOGIN_RESULT = "login_result"

# Readings arrive about once a day. Polling this often also renews the refresh
# token well inside its sliding lifetime, so the login never lapses while Home
# Assistant is running.
UPDATE_INTERVAL = timedelta(hours=2, minutes=30)

# How many months back to look on the first import.
BACKFILL_MONTHS = 24
