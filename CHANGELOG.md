# Changelog

## 1.00.3
- Fixed "UI dynamic list function returned illegal ID string" in the account, trigger and notification menus.

## 1.00.2
- Login details moved from the plugin configuration into each NWL Account device, so several accounts can be monitored.
- "Find Accounts on This Login" button for logins with more than one account.
- Notifications merged into the NWL Account device; the separate notifications device has been removed.
- NWL Smart Meter device now has its own settings: linked account, check interval and data window.
- Triggers can be limited to one account or fire for any account.
- Fixed devices not starting because they had no settings dialog.

## 1.00.1
- Smart meter usage from NWL's hourly data: latest complete day, yesterday, last 7 days and latest hour (litres and cost), estimated-hour count, daily totals and last 48 hours as JSON.
- Portal session handling corrected (account summary, then select account, then account details) so the smart usage endpoints answer.
- Smart token refreshed before its real 10-minute expiry, with automatic retry when the portal reports it as unauthorised.
- Hourly readings placed on the correct UK hour across clock changes.
- New options: smart data check interval and data window.

## 1.00.0
- First build (not publicly released): account and billing, smart meter placeholder with "data available" trigger, notifications with read/unread.
