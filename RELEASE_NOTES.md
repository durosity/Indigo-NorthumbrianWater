## Northumbrian Water 1.00.1

First public release. Brings your Northumbrian Water (nwl.co.uk) online account into Indigo.

**Account & Billing**: balance (in credit or owed), last bill and its period, next bill due, last payment, next Direct Debit instalment, and up to three years of bills and payments.

**Smart Meter**: waits until NWL starts receiving your smart meter's readings, then fires a trigger and shows daily, 7-day and hourly usage with NWL's own cost figures. Also shows NWL's last recorded reading and leak or high-usage alerts.

**Notifications**: the notices from the website's Notifications tab plus supply problems near your postcode, each with a read/unread flag and actions to mark them read.

**Triggers**: smart data available, new bill, new payment, new notification, leak or high usage alert, login failed.

Unofficial: uses the same API as the nwl.co.uk account pages, so it may stop working if NWL changes its website. Smart meter handling is based on the findings of [ha-northumbrian-water](https://github.com/Garywoo/ha-northumbrian-water) by Gary Woodhouse.

`nwl_probe.py` in the plugin's `Server Plugin` folder is a Terminal script that checks sign-in and prints only the structure of each response.
