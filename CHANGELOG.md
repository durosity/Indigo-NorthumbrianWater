# Changelog

## 1.00.1
- Smart meter usage from NWL's hourly data: latest complete day, yesterday, last 7 days and latest hour (litres and cost), estimated-hour count, daily totals and last 48 hours as JSON.
- Portal session handling corrected (account summary, then select account, then account details) so the smart usage endpoints answer.
- Smart token refreshed before its real 10-minute expiry, with automatic retry when the portal reports it as unauthorised.
- Hourly readings placed on the correct UK hour across clock changes.
- New options: smart data check interval and data window.

## 1.00.0
- First build (not publicly released): account and billing, smart meter placeholder with "data available" trigger, notifications with read/unread.
