# Northumbrian Water for Indigo

An [Indigo](https://www.indigodomo.com) plugin for Northumbrian Water (nwl.co.uk) customers. It signs in to your NWL online account and brings your billing, smart meter status and account notifications into Indigo.

> Unofficial. This plugin uses the same web API as the nwl.co.uk "My account" pages. It isn't supported by Northumbrian Water and may stop working if they change their website.

## Devices

**NWL Account**: holds the nwl.co.uk login for one account, so you can add one per account you want to monitor. Shows the balance (with "in credit" / "owed" text), last bill date, amount and period, next bill due, last payment, next Direct Debit instalment, paperless and metered status, number of occupiers, and up to three years of bills and payments as JSON.

It also carries the account's notifications: the notices the website shows in its Notifications tab (missing phone number or occupier count, yearly profile check, Priority Services re-verification, meter reading requests, price-promise messages, Direct Debit eligibility, smart meter leak/high-usage alerts) plus, optionally, supply problems near the property. Each has a read/unread flag kept by the plugin, with an unread count, the latest unread notice and the full list as JSON. Notices disappear automatically when NWL stops reporting them.

If one login has several accounts, use **Find Accounts on This Login** in the device settings to pick which one the device follows.

**NWL Smart Meter**: linked to an NWL Account device. It starts as a placeholder until your smart meter's data reaches NWL, then shows your usage. While waiting it checks the last few days for data and sets `smartDataAvailable` true (firing a trigger) when hourly readings appear or the meter's smart status becomes `COMM`. Once live it shows the latest complete day's litres and cost, yesterday, the last 7 days, the latest hour, a count of estimated hours, and daily totals and the last 48 hours as JSON. It also shows the meter serial, install date, NWL's last recorded reading, whether NWL has asked for a reading, and leak or high-usage alerts.

## Triggers

Each trigger can be limited to one account or fire for any account.

- Smart meter data has become available
- New bill issued
- New payment recorded
- New notification received
- Leak or high usage alert raised
- Login to NWL account failed

## Actions

Per account: Refresh now, Check smart meter data now, Mark notification as read, Mark all notifications as read, Mark all notifications as unread. The plugin menu has Refresh Now, Check Smart Meter Data Now and Mark All Notifications as Read for every account, plus **List Notifications in Event Log**.

## Setup

1. Install the plugin.
2. Create an **NWL Account** device and enter the email and password you use on nwl.co.uk. Repeat for any other accounts.
3. Optionally create an **NWL Smart Meter** device and choose its account device.

Each account is checked every 12 hours by default (set per device) and smart meter data every 12 hours.

## Notes

- NWL account balances are negative when you're in credit; `balanceText` spells this out.
- "Mark as read" is stored in the plugin only. NWL's website has no read/unread flag for most of these notices.
- NWL publishes smart readings a day or two late and sometimes fills in missing hours later, so every check re-reads a rolling window (7 days by default). Costs are NWL's own per-hour figures and exclude standing charges.
- Days are UK local days. NWL's own daily graph groups by UTC day, so in summer its daily totals can differ from the plugin's by one hour's usage.
- `nwl_probe.py` in the plugin's `Server Plugin` folder is a Terminal test script that checks sign-in and prints only the structure of each response, not your data.

## Credits

The smart meter session handling, token rotation and hourly data parsing are based on the findings of Gary Woodhouse's [ha-northumbrian-water](https://github.com/Garywoo/ha-northumbrian-water) Home Assistant integration (MIT licence), which worked out how the NWL portal's usage endpoints behave.

## Changelog

**1.00.3**: Fixed "UI dynamic list function returned illegal ID string" in the account, trigger and notification menus.

**1.00.2**: Login details moved into the NWL Account device, so several accounts can be monitored; notifications merged into the account device; smart meter device linked to an account; triggers can be limited to one account. Fixes devices not starting because they had no settings dialog.

**1.00.1**: Smart meter usage from NWL's hourly data (daily, 7-day and latest-hour states with cost), corrected portal session handling and smart token rotation, configurable data window.

**1.00.0**: First release: account and billing, smart meter placeholder, notifications with read/unread.

## Requirements

Indigo 2022.1 or later (Server API 3.4), Python package `requests` (installed automatically from `requirements.txt`).

## Licence

MIT
