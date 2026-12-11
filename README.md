# Northumbrian Water for Indigo

An [Indigo](https://www.indigodomo.com) plugin for Northumbrian Water (nwl.co.uk) customers. It signs in to your NWL online account and brings your billing, smart meter status and account notifications into Indigo.

> Unofficial. This plugin uses the same web API as the nwl.co.uk "My account" pages. It isn't supported by Northumbrian Water and may stop working if they change their website.

## Devices

**NWL Account & Billing**: account balance (with "in credit" / "owed" text), last bill date, amount and period, next bill due, last payment, next Direct Debit instalment, paperless and metered status, number of occupiers, and up to three years of bills and payments as JSON.

**NWL Smart Meter**: starts as a placeholder until your smart meter's data reaches NWL, then shows your usage. While waiting it checks the last few days for data and sets `smartDataAvailable` true (firing a trigger) when hourly readings appear or the meter's smart status becomes `COMM`. Once live it shows the latest complete day's litres and cost, yesterday, the last 7 days, the latest hour, a count of estimated hours, and daily totals and the last 48 hours as JSON. It also shows the meter serial, install date, NWL's last recorded reading, whether NWL has asked for a reading, and leak or high-usage alerts.

**NWL Notifications**: the notices the website shows in its Notifications tab (missing phone number or occupier count, yearly profile check, Priority Services re-verification, meter reading requests, price-promise messages, Direct Debit eligibility, smart meter leak/high-usage alerts) plus, optionally, supply problems near your postcode. Each has a read/unread flag kept by the plugin. Notifications disappear automatically when NWL stops reporting them.

## Triggers

- Smart meter data has become available
- New bill issued
- New payment recorded
- New notification received
- Leak or high usage alert raised
- Login to NWL account failed

## Actions

Refresh now, Check smart meter data now, Mark notification as read, Mark all notifications as read, Mark all notifications as unread. The same options are in the plugin menu, plus **List Notifications in Event Log**.

## Setup

1. Install the plugin and open **Plugins > Northumbrian Water > Configure**.
2. Enter the email and password you use on nwl.co.uk.
3. Create one device of each type you want (New Device > Northumbrian Water).

The account is checked every 12 hours by default and smart meter data once a day.

## Notes

- NWL account balances are negative when you're in credit; `balanceText` spells this out.
- "Mark as read" is stored in the plugin only. NWL's website has no read/unread flag for most of these notices.
- NWL publishes smart readings a day or two late and sometimes fills in missing hours later, so every check re-reads a rolling window (7 days by default). Costs are NWL's own per-hour figures and exclude standing charges.
- Days are UK local days. NWL's own daily graph groups by UTC day, so in summer its daily totals can differ from the plugin's by one hour's usage.
- `nwl_probe.py` in the plugin's `Server Plugin` folder is a Terminal test script that checks sign-in and prints only the structure of each response, not your data.

## Credits

The smart meter session handling, token rotation and hourly data parsing are based on the findings of Gary Woodhouse's [ha-northumbrian-water](https://github.com/Garywoo/ha-northumbrian-water) Home Assistant integration (MIT licence), which worked out how the NWL portal's usage endpoints behave.

## Changelog

**1.00.1**: Smart meter usage from NWL's hourly data (daily, 7-day and latest-hour states with cost), corrected portal session handling and smart token rotation, configurable data window.

**1.00.0**: First release: account and billing, smart meter placeholder, notifications with read/unread.

## Requirements

Indigo 2022.1 or later (Server API 3.4), Python package `requests` (installed automatically from `requirements.txt`).

## Licence

MIT
