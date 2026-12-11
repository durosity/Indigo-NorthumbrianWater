## Northumbrian Water 1.00.3

**Multiple accounts**: login details now live in each **NWL Account** device instead of the plugin configuration, so you can monitor more than one account. If a login has several accounts, **Find Accounts on This Login** lets you choose which one a device follows.

**Notifications moved**: the account's notifications (unread count, latest notice, full list and the mark-as-read actions) are now on the NWL Account device. The separate notifications device has been removed.

**Smart meter**: the NWL Smart Meter device is linked to an account device and has its own check interval and data window.

**Triggers**: each trigger can be limited to one account or fire for any account.

**Fixes**: devices now start properly (1.00.1 device types had no settings dialog), and the account, trigger and notification menus no longer log "illegal ID string" errors.

**Upgrading from 1.00.1**: delete your existing NWL devices, install this version, create an NWL Account device with your nwl.co.uk login, then optionally an NWL Smart Meter device linked to it.
