---
title: Laptop Not Shutting Down or Restarting Properly
platform: windows
category: shutdown
topic: power and shutdown failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - laptop will not shut down
  - laptop hangs on shutdown
  - restart is stuck
severity: medium
---

# Problem

The laptop does not shut down or restart cleanly, or it hangs while trying to power off.

## Common Symptoms

- The power menu appears but the laptop remains on
- Shutdown takes a long time or never completes
- The laptop restarts repeatedly and hangs on the logo
- Apps prevent shutdown or Windows keeps stopping services

## Possible Causes

- An app or update is still running in the background
- Windows update or driver installation is still in progress
- Corrupted system files or stalled process
- Battery or power issue during shutdown
- A stuck or failing drive or memory module

## Safe Diagnostic Steps

1. Press Ctrl + Shift + Esc and look for any app still running heavily.
2. Save work and close apps before choosing shutdown.
3. Check whether an update is pending or in progress.
4. Confirm that the laptop is connected to AC power if the battery is low.
5. Restart the system in Safe Mode to determine whether a software conflict is blocking shutdown.

## Step-by-Step Fix

1. Close any app that is hanging and try shutdown again.
2. Install pending updates or finish any update process before restarting.
3. Open Command Prompt as administrator and run `shutdown /r /t 0` to force a restart if needed.
4. If the issue reappears, use Windows Recovery options to repair the system.
5. Run a full check for file corruption or driver issues once the laptop is stable.

## Verification

- The laptop should shut down or restart normally without hanging.
- No app should be left in a frozen state after the restart.
- Windows should start cleanly after a proper restart.

## When to Escalate

- The laptop freezes repeatedly on every shutdown or restart
- The system is unstable after updates or driver changes
- It shows repeated errors or hardware warnings during normal use

## Safety Notes

- Do not force shutdown repeatedly if the laptop is performing a Windows update.
- If the system is unstable, back up data before deeper repair steps.
- A stuck shutdown can be a sign of failing storage or hardware and should be checked if it keeps repeating.
